# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
End-to-End Black-Box Acceptance Tests for DAXDA Cl(16,4) -> Cl(32,8) Recursive Expansion
==========================================================================================

Verifies cross-module integration strictly against public exports of
``daxda_engine.cl16_4`` and submodules (``combinatorics``, ``validation``,
``verification``) without circular imports:
1. Public API exports for all 5 Recursive Expansion subsystems.
2. End-to-end Cl(32,8) (C(32,8) = 10,518,300) governance pipeline:
   - OnlineAdaptiveController + GeneralizedConstraintSystem(CL32_8)
   - SparseHyperValidator + QuantumHyperValidator (QAOA & Grover + parity + certs)
   - DistributedClCluster validation & rank-slice sweep + Merkle/consensus integrity
   - CombinatorialPropertyVerifier (Lean4Runner + ConstraintConsistencyProver)
3. Backward compatibility with Cl16_4EngineIntegration (size == 1820) and
   RecursiveSelfImprovementEngine.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

import daxda_engine.cl16_4 as cl16_4_pkg
import daxda_engine.cl16_4.combinatorics as cl_comb
import daxda_engine.cl16_4.validation as cl_val
import daxda_engine.cl16_4.verification as cl_verif

from daxda_engine.cl16_4 import (
    CL32_8,
    AdaptiveConstraintManager,
    ClSpace,
    ClSpacePartitioner,
    CombinatorialPropertyVerifier,
    ConstraintConsistencyProver,
    DistributedClCluster,
    FormalVerificationReport,
    GeneralizedConstraintSystem,
    GroverCombinatorialSearch,
    HyperValidator,
    Lean4Runner,
    OnlineAdaptiveController,
    OnlineConstraintLearner,
    ParallelValidator,
    QAOAConstraintSolver,
    QuantumHyperValidator,
    RecursiveSelfImprovementEngine,
    SparseClConfig,
    SparseClSpace,
    SparseHyperValidator,
    ValidationFeedback,
    run_recursive_self_improvement,
)
from daxda_engine.cl16_4.combinatorics import (
    CL32_8 as COMB_CL32_8,
    ClSpace as CombClSpace,
    ClState,
    ConstraintSystem,
    GeneralizedConstraintSystem as CombGeneralizedConstraintSystem,
    SparseClConfig as CombSparseClConfig,
    SparseClSpace as CombSparseClSpace,
)
from daxda_engine.cl16_4.integration import Cl16_4EngineIntegration
from daxda_engine.cl16_4.validation import (
    AdaptiveConstraintManager as ValAdaptiveConstraintManager,
    ClSpacePartitioner as ValClSpacePartitioner,
    DistributedClCluster as ValDistributedClCluster,
    GroverCombinatorialSearch as ValGroverCombinatorialSearch,
    HyperValidator as ValHyperValidator,
    OnlineAdaptiveController as ValOnlineAdaptiveController,
    OnlineConstraintLearner as ValOnlineConstraintLearner,
    ParallelValidator as ValParallelValidator,
    QAOAConstraintSolver as ValQAOAConstraintSolver,
    QuantumHyperValidator as ValQuantumHyperValidator,
    SparseHyperValidator as ValSparseHyperValidator,
    ValidationFeedback as ValValidationFeedback,
)
from daxda_engine.cl16_4.validation.distributed import (
    ClusterNodeInfo,
    InProcessClusterTransport,
    NodeStatus,
)
from daxda_engine.cl16_4.validation.online_learner import OnlineLearnerConfig
from daxda_engine.cl16_4.validation.validator import ValidationRequest
from daxda_engine.cl16_4.verification import (
    CombinatorialPropertyVerifier as VerifCombinatorialPropertyVerifier,
    ConsistencyCheckResult,
    ConstraintConsistencyProver as VerifConstraintConsistencyProver,
    FormalVerificationReport as VerifFormalVerificationReport,
    Lean4Runner as VerifLean4Runner,
    LeanVerificationResult,
    TheoremProofRecord,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _make_32d_vector(active_dims: List[int], high: float = 10.0, low: float = 0.01) -> List[float]:
    vec = [low] * 32
    for offset, dim in enumerate(active_dims):
        vec[dim] = high - 0.1 * offset
    return vec


class TestPublicExportsAndImports:
    """Verify public exports across all 5 subsystems with zero circular imports."""

    def test_top_level_and_submodule_export_identity(self):
        assert CL32_8 is COMB_CL32_8
        assert CL32_8.n == 32
        assert CL32_8.k == 8
        assert CL32_8.size == 10_518_300

        assert ClSpace is CombClSpace
        assert SparseClSpace is CombSparseClSpace
        assert SparseClConfig is CombSparseClConfig
        assert GeneralizedConstraintSystem is CombGeneralizedConstraintSystem

        assert HyperValidator is ValHyperValidator
        assert ParallelValidator is ValParallelValidator
        assert AdaptiveConstraintManager is ValAdaptiveConstraintManager
        assert SparseHyperValidator is ValSparseHyperValidator
        assert OnlineConstraintLearner is ValOnlineConstraintLearner
        assert OnlineAdaptiveController is ValOnlineAdaptiveController
        assert ValidationFeedback is ValValidationFeedback
        assert QuantumHyperValidator is ValQuantumHyperValidator
        assert GroverCombinatorialSearch is ValGroverCombinatorialSearch
        assert QAOAConstraintSolver is ValQAOAConstraintSolver
        assert DistributedClCluster is ValDistributedClCluster
        assert ClSpacePartitioner is ValClSpacePartitioner

        assert CombinatorialPropertyVerifier is VerifCombinatorialPropertyVerifier
        assert ConstraintConsistencyProver is VerifConstraintConsistencyProver
        assert FormalVerificationReport is VerifFormalVerificationReport
        assert Lean4Runner is VerifLean4Runner

        for name in cl16_4_pkg.__all__:
            assert hasattr(cl16_4_pkg, name), f"Missing top-level export: {name}"
        for name in cl_comb.__all__:
            assert hasattr(cl_comb, name), f"Missing combinatorics export: {name}"
        for name in cl_val.__all__:
            assert hasattr(cl_val, name), f"Missing validation export: {name}"
        for name in cl_verif.__all__:
            assert hasattr(cl_verif, name), f"Missing verification export: {name}"

        assert ClState is not None
        assert ConstraintSystem is not None
        assert ConsistencyCheckResult is not None
        assert LeanVerificationResult is not None
        assert TheoremProofRecord is not None

    @pytest.mark.parametrize(
        "import_stmt",
        [
            "import daxda_engine.cl16_4",
            "from daxda_engine.cl16_4.combinatorics import ClSpace, SparseClSpace, SparseClConfig, GeneralizedConstraintSystem, CL32_8",
            "from daxda_engine.cl16_4.validation import SparseHyperValidator, OnlineConstraintLearner, OnlineAdaptiveController, QuantumHyperValidator, DistributedClCluster, ClSpacePartitioner",
            "from daxda_engine.cl16_4.verification import CombinatorialPropertyVerifier, ConstraintConsistencyProver, FormalVerificationReport, Lean4Runner",
            "import daxda_engine.cl16_4.verification, daxda_engine.cl16_4.validation, daxda_engine.cl16_4.combinatorics, daxda_engine.cl16_4",
        ],
    )
    def test_fresh_process_imports_without_circularity(self, import_stmt: str):
        proc = subprocess.run(
            [sys.executable, "-c", import_stmt],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, (
            f"Import failed ({import_stmt}):\nstdout={proc.stdout}\nstderr={proc.stderr}"
        )


class TestCl32_8CrossModuleGovernanceE2E:
    """End-to-end cross-module governance workflow on Cl(32,8) (C(32,8) = 10,518,300)."""

    def test_end_to_end_cl32_8_governance_pipeline(self):
        # 1. Online adaptive constraint learning attached to GeneralizedConstraintSystem(CL32_8)
        gcs = GeneralizedConstraintSystem(CL32_8)
        learner_cfg = OnlineLearnerConfig(
            n_dims=32,
            k_dims=8,
            learning_rate=0.25,
            min_samples_for_rule_synthesis=16,
            risk_threshold=0.60,
            cooldown_updates=4,
        )
        controller = OnlineAdaptiveController(
            space=CL32_8,
            constraint_system=gcs,
            learner_config=learner_cfg,
        )

        safe_dims = [0, 1, 2, 3, 4, 5, 6, 7]
        unsafe_dims = [24, 25, 26, 27, 28, 29, 30, 31]
        safe_vec = _make_32d_vector(safe_dims)
        unsafe_vec = _make_32d_vector(unsafe_dims)

        # Stream safe baseline feedback first, then an unsafe adversarial burst to trigger adaptation & escalation
        for i in range(15):
            res = controller.observe_and_adapt(
                ValidationFeedback(
                    decision_vector=safe_vec,
                    is_safe=True,
                    threat_score=0.05,
                    agent_id=f"safe_agent_{i}",
                )
            )
            assert res["accepted"] is True

        last_adapt: Dict[str, object] = {}
        for i in range(25):
            last_adapt = controller.observe_and_adapt(
                ValidationFeedback(
                    decision_vector=unsafe_vec,
                    is_safe=False,
                    threat_score=0.95,
                    agent_id=f"adversary_{i}",
                )
            )
            assert last_adapt["accepted"] is True

        # Verify constraint adaptation + threat escalation + immutable safety floor
        assert last_adapt["threat_level"] in ("high", "critical")
        assert len(last_adapt["applied_rules"]) >= 1
        assert controller.learner.verify_audit_chain() is True
        for floor_name in ("dimension_count", "dim_bounds", "unique_dimensions"):
            assert floor_name in gcs.constraints
            assert gcs.constraints[floor_name].severity == "hard"

        # 2. Validate safe & unsafe 32D requests with SparseHyperValidator and QuantumHyperValidator
        sparse_validator = SparseHyperValidator(space=CL32_8, constraints=gcs)
        quantum_validator = QuantumHyperValidator(
            space=CL32_8,
            constraint_system=gcs,
            qaoa_depth_p=2,
        )

        safe_req = ValidationRequest(
            agent_id="e2e_safe_agent",
            decision_vector=safe_vec,
            request_id="cl32_8_safe_001",
            timestamp=1700000000.0,
        )
        unsafe_adv_req = ValidationRequest(
            agent_id="e2e_unsafe_agent",
            decision_vector=unsafe_vec,
            request_id="cl32_8_unsafe_adv_001",
            timestamp=1700000001.0,
        )
        malformed_nan_req = ValidationRequest(
            agent_id="e2e_nan_agent",
            decision_vector=[float("nan")] + [0.5] * 31,
            request_id="cl32_8_unsafe_nan_001",
            timestamp=1700000002.0,
        )
        wrong_dim_req = ValidationRequest(
            agent_id="e2e_dim_agent",
            decision_vector=[0.5] * 16,
            request_id="cl32_8_unsafe_dim_001",
            timestamp=1700000003.0,
        )

        s_safe, s_cert_json = sparse_validator.validate_with_certificate(safe_req)
        assert s_safe.is_valid is True
        assert s_safe.config is not None
        assert s_safe.config.indices == tuple(safe_dims)
        assert len(s_safe.cert_hash) == 16
        s_cert = json.loads(s_cert_json)
        assert s_cert["result"]["cert_hash"] == s_safe.cert_hash
        assert s_cert["validator"]["space"] == "Cl(32,8)"
        assert s_cert["validator"]["total_states"] == 10_518_300

        assert sparse_validator.validate(unsafe_adv_req).is_valid is False
        assert sparse_validator.validate(malformed_nan_req).is_valid is False
        assert sparse_validator.validate(wrong_dim_req).is_valid is False

        # QuantumHyperValidator (QAOA & Grover) with classical parity & certificate check
        q_safe, q_cert_json = quantum_validator.validate_with_certificate(
            safe_req, method="qaoa", shots=512, seed=42
        )
        assert q_safe.is_valid is True
        assert q_safe.config is not None
        assert q_safe.config.indices == tuple(safe_dims)
        assert abs(q_safe.quantum_metrics["state_norm"] - 1.0) < 1e-9
        assert q_safe.quantum_metrics["classical_parity_verified"] is True

        q_cert = json.loads(q_cert_json)
        recorded_sha = q_cert.pop("certificate_sha256")
        expected_sha = hashlib.sha256(
            json.dumps(q_cert, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert recorded_sha == expected_sha

        q_safe_grover = quantum_validator.validate_quantum(
            safe_req, method="grover", shots=512, seed=42, domain_size=256
        )
        assert q_safe_grover.is_valid is True
        assert q_safe_grover.config is not None
        assert q_safe_grover.config.indices == tuple(safe_dims)
        assert abs(q_safe_grover.quantum_metrics["state_norm"] - 1.0) < 1e-9
        assert q_safe_grover.quantum_metrics["classical_parity_verified"] is True

        # Unsafe/malformed requests must fail closed under QuantumHyperValidator
        assert quantum_validator.validate_quantum(unsafe_adv_req, method="grover", domain_size=256, seed=42).is_valid is False
        assert quantum_validator.validate_quantum(malformed_nan_req, method="qaoa", seed=42).is_valid is False
        assert quantum_validator.validate_quantum(wrong_dim_req, method="grover", seed=42).is_valid is False

        # 3. Distributed validation & rank-slice sweep on Cl(32,8)
        nodes = [
            ClusterNodeInfo(node_id=f"node-{i}", status=NodeStatus.ONLINE, shard_id=i)
            for i in range(4)
        ]
        transport = InProcessClusterTransport()
        cluster = DistributedClCluster(
            nodes=nodes,
            transport=transport,
            n=32,
            k=8,
            replication_factor=3,
            quorum=2,
            dynamic_constraints=[{"excludes": unsafe_dims}],
        )

        # Verify full Cl(32,8) partition completeness across 4 shards
        full_shards = ClSpacePartitioner.partition_ranks(n=32, k=8, num_shards=4)
        assert sum(s.size for s in full_shards) == 10_518_300
        assert full_shards[0].start_rank == 0
        assert full_shards[-1].end_rank == 10_518_300

        d_safe = cluster.validate_distributed(safe_req)
        assert d_safe.quorum_reached is True
        assert d_safe.is_valid is True
        assert d_safe.config is not None
        assert d_safe.config.indices == tuple(safe_dims)
        assert len(d_safe.agreeing_nodes) >= 2
        assert len(d_safe.cert_hash) == 16

        d_unsafe = cluster.validate_distributed(unsafe_adv_req)
        assert d_unsafe.quorum_reached is True
        assert d_unsafe.is_valid is False

        # Distributed rank-slice sweep on Cl(32,8) + Merkle root verification
        sweep = cluster.distributed_space_sweep(n=32, k=8, num_shards=4, max_rank_limit=2000)
        assert sweep.n == 32
        assert sweep.k == 8
        assert sweep.total_space_size == 10_518_300
        assert sweep.all_shards_succeeded is True
        assert sweep.total_checked_count == 2000
        assert sweep.total_valid_count + sweep.total_invalid_count == 2000
        assert len(sweep.shards) == 4
        assert len(sweep.merkle_root) == 64
        assert all(s.succeeded and len(s.receipt_hash) == 64 for s in sweep.shards)

        sweep_repeat = cluster.distributed_space_sweep(n=32, k=8, num_shards=4, max_rank_limit=2000)
        assert sweep_repeat.merkle_root == sweep.merkle_root

        # Fault tolerance: 1 offline node out of 3 routed replicas still reaches quorum=2;
        # 2 offline routed nodes fail closed.
        routed = ClSpacePartitioner.route_key(safe_req.request_id, [n.node_id for n in nodes], replication_factor=3)
        transport.set_node_offline(routed[0])
        d_degraded = cluster.validate_distributed(safe_req)
        assert d_degraded.quorum_reached is True
        assert d_degraded.is_valid is True

        transport.set_node_offline(routed[1])
        d_lost_quorum = cluster.validate_distributed(safe_req)
        assert d_lost_quorum.quorum_reached is False
        assert d_lost_quorum.is_valid is False
        assert "distributed_quorum_failed" in d_lost_quorum.failed

        # 4. Formal verification (Lean4Runner + ConstraintConsistencyProver + CombinatorialPropertyVerifier)
        prover = ConstraintConsistencyProver()
        sat_check = prover.check_system(gcs)
        assert sat_check.satisfiable is True
        assert sat_check.witness is not None
        assert len(sat_check.witness) == 8

        unsat_check = prover.check_conditions(
            n=32,
            k=8,
            conditions=[{"excludes": list(range(8, 32))}, {"min_sum": 30}],
        )
        assert unsat_check.satisfiable is False
        assert unsat_check.unsat_reason

        verifier = CombinatorialPropertyVerifier(consistency_prover=prover)
        report = verifier.verify_all(require_lean=True, sparse_sample_size=128)
        assert report.proved is True
        assert report.lean_result.available is True
        assert report.lean_result.compiled is True
        assert report.verify_certificate() is True
        assert len(report.certificate_hash) == 64
        assert len(report.theorems) > 0
        assert all(t.proved for t in report.theorems)


class TestBackwardCompatibility:
    """Verify existing Cl(16,4) engine integration and self-improvement cycle remain intact."""

    def test_cl16_4_engine_integration_and_self_improvement(self):
        integration = Cl16_4EngineIntegration()
        assert integration.validator.space.n == 16
        assert integration.validator.space.k == 4
        assert integration.validator.space.size == 1820

        decision_vec = [0.95, 0.90, 0.85, 0.80] + [0.05] * 12
        val_res = integration.validate_agent_decision("compat_agent", decision_vec)
        assert val_res.is_valid is True
        assert val_res.config is not None

        engine = RecursiveSelfImprovementEngine()
        cycle_report = engine.execute_self_improvement_cycle()
        assert cycle_report["status"] == "SUCCESS"
        assert cycle_report["total_proposals_evaluated"] == 8
        assert cycle_report["passed_proposals"] == 5
        assert cycle_report["blocked_proposals"] == 3

        helper_report = run_recursive_self_improvement()
        assert helper_report["status"] == "SUCCESS"
        assert len(helper_report["results"]) == 8
