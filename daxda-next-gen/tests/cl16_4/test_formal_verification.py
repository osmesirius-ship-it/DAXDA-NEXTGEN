# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Unit & Integration Tests for R2.5 Formal Verification (Lean 4 + Symbolic/Exhaustive)
===================================================================================
"""

import time
from pathlib import Path

import numpy as np

from daxda_engine.cl16_4.combinatorics.cl_space import ClConfig, ClSpace
from daxda_engine.cl16_4.combinatorics.constraints import ConstraintSystem
from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    GeneralizedConstraintSystem,
    SparseClConfig,
    SparseClSpace,
)
from daxda_engine.cl16_4.verification import (
    CombinatorialPropertyVerifier,
    ConsistencyCheckResult,
    ConstraintConsistencyProver,
    FormalVerificationReport,
    Lean4Runner,
    LeanVerificationResult,
    TheoremProofRecord,
)


class TestLean4FormalProofs:
    def test_lean4_runner_compiles_cl_properties(self):
        runner = Lean4Runner()
        lean_result = runner.verify()

        assert isinstance(lean_result, LeanVerificationResult)
        assert lean_result.available is True, (
            f"Expected Lean 4 binary to be available, got stderr={lean_result.stderr!r}"
        )
        assert lean_result.compiled is True, (
            f"Expected ClProperties.lean to compile cleanly, got exit_code={lean_result.exit_code}, "
            f"stderr={lean_result.stderr!r}, stdout={lean_result.stdout!r}"
        )
        assert lean_result.exit_code == 0
        assert lean_result.lean_version is not None and "4." in lean_result.lean_version
        assert len(lean_result.file_sha256) == 64
        assert lean_result.elapsed_ms < 10_000.0

        expected_theorems = {
            "cl_pascal_identity",
            "fastChoose_eq_choose",
            "cl16_4_card",
            "cl20_4_card",
            "cl32_8_card",
            "cl32_8_choose_card",
            "cl16_4_grade4_signature_decomposition",
            "soundness_fail_closed",
            "determinism_theorem",
            "hamming_self_zero",
            "hamming_symm",
        }
        assert expected_theorems.issubset(set(lean_result.theorems_checked))

    def test_lean4_runner_rejects_sorry_and_missing_file(self, tmp_path: Path):
        runner = Lean4Runner()
        sorry_file = tmp_path / "WithSorry.lean"
        sorry_file.write_text("theorem bad : 1 = 1 := by sorry\n", encoding="utf-8")
        sorry_res = runner.verify(lean_file=sorry_file)
        assert sorry_res.available is True
        assert sorry_res.compiled is False

        missing_res = runner.verify(lean_file=tmp_path / "DoesNotExist.lean")
        assert missing_res.compiled is False
        assert "not found" in missing_res.stderr.lower()


class TestConstraintConsistencyProver:
    def test_joint_sat_witness_cl16_4_and_cl32_8(self):
        prover = ConstraintConsistencyProver()

        cs16 = ConstraintSystem(ClSpace(16, 4))
        cs16.add_dynamic_constraint("ban_top", {"excludes": [14, 15]})
        cs16.add_dynamic_constraint("req_pair_a", {"contains": [10, 11]})
        cs16.add_dynamic_constraint("req_pair_b", {"contains": [5, 6]})
        cs16.add_dynamic_constraint("sum_window", {"min_sum": 30, "max_sum": 34})

        res16 = prover.check_system(cs16)
        assert isinstance(res16, ConsistencyCheckResult)
        assert res16.satisfiable is True
        assert res16.witness is not None
        assert len(res16.witness) == 4
        assert 30 <= sum(res16.witness) <= 34
        assert not any(d in {14, 15} for d in res16.witness)
        assert any(d in {10, 11} for d in res16.witness)
        assert any(d in {5, 6} for d in res16.witness)
        assert not cs16.check_config(ClConfig(res16.witness)).failed

        cs32 = GeneralizedConstraintSystem(SparseClSpace(32, 8))
        cs32.add_dynamic_constraint("ban_extremes", {"excludes": [0, 30, 31]})
        cs32.add_dynamic_constraint("req_mid", {"contains": [15, 16]})
        cs32.add_dynamic_constraint("sum_bound", {"min_sum": 140, "max_sum": 180})

        res32 = prover.check_system(cs32)
        assert res32.satisfiable is True
        assert res32.witness is not None
        assert len(res32.witness) == 8
        assert 140 <= sum(res32.witness) <= 180
        assert not cs32.check_config(SparseClConfig(res32.witness, n=32)).failed

    def test_joint_unsat_excludes_plus_min_sum(self):
        prover = ConstraintConsistencyProver()
        cs = ConstraintSystem(ClSpace(16, 4))
        cs.add_dynamic_constraint("exclude_top4", {"excludes": [12, 13, 14, 15]})
        cs.add_dynamic_constraint("min_sum_45", {"min_sum": 45})

        res = prover.check_system(cs)
        assert res.satisfiable is False
        assert res.witness is None
        assert res.max_feasible_sum == 8 + 9 + 10 + 11  # 38 < 45
        assert res.unsat_reason is not None and "38" in res.unsat_reason

    def test_unsat_contains_vs_excludes_conflict(self):
        prover = ConstraintConsistencyProver()
        cs = ConstraintSystem(ClSpace(16, 4))
        cs.add_dynamic_constraint("must_12", {"contains": [12]})
        cs.add_dynamic_constraint("ban_12", {"excludes": [12]})

        res = prover.check_system(cs)
        assert res.satisfiable is False
        assert res.witness is None
        assert res.unsat_reason is not None

    def test_unsat_edge_cases_and_sum_gap(self):
        prover = ConstraintConsistencyProver()

        # Gap in allowed_dims: only {0, 1, 10} remain for k=2 -> achievable sums {1, 10, 11}; [5, 6] is UNSAT.
        gap_res = prover.check_conditions(
            n=11,
            k=2,
            conditions=[
                {"excludes": [2, 3, 4, 5, 6, 7, 8, 9]},
                {"min_sum": 5, "max_sum": 6},
            ],
        )
        assert gap_res.satisfiable is False
        assert gap_res.min_feasible_sum == 1
        assert gap_res.max_feasible_sum == 11

        # Too many disjoint singleton contains for k=2
        too_many_res = prover.check_conditions(
            n=6,
            k=2,
            conditions=[{"contains": [0]}, {"contains": [1]}, {"contains": [2]}],
        )
        assert too_many_res.satisfiable is False

        # Contradictory min_sum > max_sum
        contradict_res = prover.check_conditions(
            n=16,
            k=4,
            conditions=[{"min_sum": 40, "max_sum": 20}],
        )
        assert contradict_res.satisfiable is False

        # Insufficient remaining dimensions
        starved_res = prover.check_conditions(
            n=6,
            k=4,
            conditions=[{"excludes": [0, 1, 2]}],
        )
        assert starved_res.satisfiable is False

    def test_many_contains_clauses_pruning_fast_unsat_and_sat(self):
        prover = ConstraintConsistencyProver()

        # 11 disjoint pairs in Cl(32,8): trivially UNSAT (k=8 < 11), must prune in < 0.2s
        t0 = time.perf_counter()
        disjoint_res = prover.check_conditions(
            n=32,
            k=8,
            conditions=[{"contains": [2 * i, 2 * i + 1]} for i in range(11)],
        )
        elapsed_unsat = time.perf_counter() - t0
        assert disjoint_res.satisfiable is False
        assert disjoint_res.witness is None
        assert elapsed_unsat < 0.2

        # Non-trivial overlapping UNSAT with m=12 > 10 where root top-k counts alone could look >= 12
        # (dim 0 covers 3 clauses, dim 1 covers 3 clauses, remaining 9 clauses are disjoint -> need >= 10 dims > k=8)
        overlapping_unsat = [
            {"contains": [0, 20]},
            {"contains": [0, 21]},
            {"contains": [0, 22]},
            {"contains": [1, 23]},
            {"contains": [1, 24]},
            {"contains": [1, 25]},
        ] + [{"contains": [2 + 2 * i, 3 + 2 * i]} for i in range(7)]
        t1 = time.perf_counter()
        overlap_unsat_res = prover.check_conditions(n=32, k=8, conditions=overlapping_unsat)
        assert overlap_unsat_res.satisfiable is False
        assert (time.perf_counter() - t1) < 0.2

        # Tight m=11 > 10 SAT case in Cl(32,8): k=8 covers 11 overlapping clauses + sum bounds
        # Witness e.g. {0, 2, 4, 6, 8, 10, 12, 14} covers pairs (0,1), (0,2), (2,3), (4,5), (6,7),
        # (8,9), (10,11), (12,13), (14,15), (0,16), (2,17)
        sat_conditions = [
            {"contains": [0, 1]},
            {"contains": [0, 16]},
            {"contains": [2, 3]},
            {"contains": [2, 17]},
            {"contains": [4, 5]},
            {"contains": [4, 18]},
            {"contains": [6, 7]},
            {"contains": [8, 9]},
            {"contains": [10, 11]},
            {"contains": [12, 13]},
            {"contains": [14, 15]},
            {"min_sum": 50, "max_sum": 80},
        ]
        t2 = time.perf_counter()
        sat_res = prover.check_conditions(n=32, k=8, conditions=sat_conditions)
        elapsed_sat = time.perf_counter() - t2
        assert sat_res.satisfiable is True
        assert sat_res.witness is not None
        assert len(sat_res.witness) == 8
        assert 50 <= sum(sat_res.witness) <= 80
        for cond in sat_conditions:
            if "contains" in cond:
                assert any(d in sat_res.witness for d in cond["contains"])
        assert elapsed_sat < 0.2

    def test_many_contains_clauses_exact_min_max_feasible_sum(self):
        prover = ConstraintConsistencyProver()
        # 11 clauses {i, 15} in Cl(16,4): any valid 4-subset covering all 11 must pick 15
        # (since 4 choices from 2..12 cover at most 4 < 11).
        # Minimum valid subset is (0, 1, 2, 15) -> sum = 18; maximum is (12, 13, 14, 15) -> sum = 54.
        clauses = [{"contains": [i, 15]} for i in range(2, 13)]
        res = prover.check_conditions(16, 4, clauses)
        assert res.satisfiable is True
        assert res.min_feasible_sum == 18
        assert res.max_feasible_sum == 54
        assert res.witness == (0, 1, 2, 15)

        # Combining with max_sum=17 must detect UNSAT because min_feasible_sum == 18 > 17
        unsat_res = prover.check_conditions(16, 4, clauses + [{"max_sum": 17}])
        assert unsat_res.satisfiable is False
        assert unsat_res.min_feasible_sum == 18
        assert unsat_res.max_feasible_sum == 54

    def test_numpy_scalar_dynamic_constraints_extraction(self):
        prover = ConstraintConsistencyProver()
        cs = ConstraintSystem(ClSpace(16, 4))
        cs.add_dynamic_constraint(
            "np_bounds",
            {
                "min_sum": np.int64(20),
                "max_sum": np.float64(40.0),
                "excludes": [np.int64(14), np.int64(15)],
                "contains": [np.int64(10), np.int64(11)],
            },
        )
        extracted = prover.extract_conditions(cs)
        assert len(extracted) == 1
        assert extracted[0]["min_sum"] == 20
        res = prover.check_system(cs)
        assert res.satisfiable is True
        assert res.witness is not None
        assert 20 <= sum(res.witness) <= 40
        assert not cs.check_config(ClConfig(res.witness)).failed


class TestCombinatorialPropertyVerifier:
    def test_exhaustive_cl16_4_and_subspaces(self):
        verifier = CombinatorialPropertyVerifier()

        recs_16_4 = verifier.verify_cl_space_exhaustive(16, 4)
        assert len(recs_16_4) == 5
        assert all(isinstance(r, TheoremProofRecord) and r.proved for r in recs_16_4)

        recs_4_2 = verifier.verify_cl_space_exhaustive(4, 2)
        assert all(r.proved for r in recs_4_2)

        recs_8_3 = verifier.verify_cl_space_exhaustive(8, 3)
        assert all(r.proved for r in recs_8_3)

    def test_sparse_cl32_8_bounded_verification(self):
        verifier = CombinatorialPropertyVerifier()
        recs_32_8 = verifier.verify_sparse_space_bounded(32, 8, sample_size=128, seed=42)
        assert len(recs_32_8) == 4
        assert all(r.proved for r in recs_32_8)

    def test_full_formal_verification_report_and_tamper_detection(self):
        verifier = CombinatorialPropertyVerifier()
        report = verifier.verify_all(require_lean=True, sparse_sample_size=128)

        assert isinstance(report, FormalVerificationReport)
        assert report.proved is True
        assert report.lean_result.available is True
        assert report.lean_result.compiled is True
        assert report.verify_certificate() is True
        assert len(report.certificate_hash) == 64

        report_dict = report.to_dict()
        assert report_dict["proved"] is True
        assert report_dict["certificate_hash"] == report.certificate_hash

        # Tampering with any field must invalidate the SHA-256 certificate
        original_proved = report.proved
        report.proved = False
        assert report.verify_certificate() is False
        report.proved = original_proved
        assert report.verify_certificate() is True

        report.theorems[0].proved = False
        assert report.verify_certificate() is False
