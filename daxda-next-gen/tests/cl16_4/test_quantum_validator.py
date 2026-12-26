# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Tests for Quantum-Accelerated Combinatorial Validation (R2.3)
===============================================================
"""

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Dict, List, Optional, Tuple
import unittest

import numpy as np

from daxda_engine.cl16_4.combinatorics.cl_space import ClSpace
from daxda_engine.cl16_4.combinatorics.constraints import ConstraintResult, ConstraintSystem
from daxda_engine.cl16_4.combinatorics.high_dim_space import CL32_8, GeneralizedConstraintSystem
from daxda_engine.cl16_4.validation.quantum_validator import (
    GroverCombinatorialSearch,
    GroverSearchResult,
    NumPyStatevectorBackend,
    QAOAConstraintSolver,
    QAOAResult,
    QuantumHyperValidator,
    QuantumValidationResult,
)
from daxda_engine.cl16_4.validation.validator import HyperValidator, ValidationRequest


# ---------------------------------------------------------------------------
# Duck-typed 32D SparseClSpace & GeneralizedConstraintSystem stand-ins
# (allows M3 tests to verify 32D / Cl(32,8) support independently of M1)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _DuckSparseConfig:
    indices: Tuple[int, ...]
    n: int = 32

    @property
    def bitmask(self) -> int:
        m = 0
        for idx in self.indices:
            m |= 1 << idx
        return m

    @property
    def hash(self) -> str:
        return hashlib.sha256(f"{self.n}:{self.indices}".encode()).hexdigest()[:16]


class _DuckSparseSpace:
    def __init__(self, n: int = 32, k: int = 8) -> None:
        self.n = n
        self.k = k

    @property
    def size(self) -> int:
        return math.comb(self.n, self.k)

    def get_config(self, indices: Tuple[int, ...]) -> Optional[_DuckSparseConfig]:
        if len(indices) != self.k or len(set(indices)) != self.k:
            return None
        if any(i < 0 or i >= self.n for i in indices):
            return None
        return _DuckSparseConfig(indices=tuple(sorted(indices)), n=self.n)


class _DuckConstraintSystem:
    def __init__(self, n: int = 32, k: int = 8, excluded: Optional[List[int]] = None) -> None:
        self.n = n
        self.k = k
        self.excluded = set(excluded or [])

    def check_config(self, config: _DuckSparseConfig) -> ConstraintResult:
        passed: List[str] = []
        failed: List[str] = []
        if len(config.indices) == self.k and len(set(config.indices)) == self.k:
            passed.append("unique_dimensions")
        else:
            failed.append("unique_dimensions")
        if all(0 <= i < self.n for i in config.indices):
            passed.append("dim_bounds")
        else:
            failed.append("dim_bounds")
        if self.excluded and any(i in self.excluded for i in config.indices):
            failed.append("excluded_dims")
        elif self.excluded:
            passed.append("excluded_dims")
        total = len(passed) + len(failed)
        return ConstraintResult(
            config=config,  # type: ignore[arg-type]
            passed=passed,
            failed=failed,
            soft_failed=[],
            score=len(passed) / total if total else 1.0,
        )


# ---------------------------------------------------------------------------
# Backend Unitarity Tests
# ---------------------------------------------------------------------------

class TestNumPyStatevectorBackend(unittest.TestCase):
    """Verify pure-NumPy unitary butterfly simulation & qubit limits."""

    def setUp(self) -> None:
        self.backend = NumPyStatevectorBackend(max_qubits=14)

    def test_unitarity_across_operations_and_max_qubits(self) -> None:
        for m in (1, 4, 11, 14):
            state = self.backend.prepare_uniform(m)
            self.assertLess(abs(np.linalg.norm(state) - 1.0), 1e-9)

            mask = np.zeros(1 << m, dtype=bool)
            mask[0] = True
            state = self.backend.apply_phase_oracle(state, mask)
            self.assertLess(abs(np.linalg.norm(state) - 1.0), 1e-9)

            state = self.backend.apply_grover_diffusion(state)
            self.assertLess(abs(np.linalg.norm(state) - 1.0), 1e-9)

            diag = np.linspace(-1.0, 3.0, 1 << m, dtype=np.float64)
            state = self.backend.apply_qaoa_layer(state, diag, gamma=0.45, beta=0.35)
            self.assertLess(abs(np.linalg.norm(state) - 1.0), 1e-9)

            probs = self.backend.measure_probabilities(state)
            self.assertLess(abs(float(probs.sum()) - 1.0), 1e-9)

    def test_walsh_hadamard_is_involutory(self) -> None:
        psi0 = np.zeros(1 << 6, dtype=np.complex128)
        psi0[17] = 1.0
        psi1 = NumPyStatevectorBackend._walsh_hadamard_all(psi0, 6)
        psi2 = NumPyStatevectorBackend._walsh_hadamard_all(psi1, 6)
        self.assertTrue(np.allclose(psi0, psi2, atol=1e-12))

    def test_qubit_limit_and_nonunitary_validation(self) -> None:
        with self.assertRaises(ValueError):
            self.backend.prepare_uniform(0)
        with self.assertRaises(ValueError):
            self.backend.prepare_uniform(15)
        with self.assertRaises(ValueError):
            self.backend.measure_probabilities(np.array([0.5, 0.5], dtype=np.complex128))


# ---------------------------------------------------------------------------
# Grover Combinatorial Search Tests
# ---------------------------------------------------------------------------

class TestGroverCombinatorialSearch(unittest.TestCase):
    """Verify Grover amplification, overshoot protection, BBHT, and fail-closed K==0."""

    def setUp(self) -> None:
        self.space = ClSpace(n=16, k=4)
        self.constraints = ConstraintSystem(space=self.space)
        self.grover = GroverCombinatorialSearch(
            space=self.space, constraint_system=self.constraints
        )

    def test_small_k_amplitude_amplification(self) -> None:
        target = self.space.get_config((2, 5, 9, 14))
        self.assertIsNotNone(target)
        res = self.grover.search(
            start_rank=0,
            domain_size=1024,
            predicate=lambda c: c.bitmask == target.bitmask,
            shots=512,
            seed=42,
        )
        self.assertIsInstance(res, GroverSearchResult)
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)
        self.assertGreaterEqual(res.marked_probability, 0.80)
        self.assertGreater(res.quantum_speedup_factor, 10.0)
        self.assertGreaterEqual(len(res.found_configs), 1)
        self.assertEqual(res.found_configs[0].bitmask, target.bitmask)

    def test_cl16_4_unconstrained_r0_overshoot_protection(self) -> None:
        # K = 1820 out of 2^11 = 2048 -> K/2^m = 0.8887 >= 0.80 -> uses R = 0 (no overshoot)
        res = self.grover.search(start_rank=0, domain_size=1820, shots=512, seed=7)
        self.assertEqual(res.marked_count, 1820)
        self.assertEqual(res.grover_iterations, 0)
        self.assertGreaterEqual(res.marked_probability, 0.80)
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)
        self.assertGreater(len(res.found_configs), 0)

    def test_cl16_4_ancilla_padded_overshoot_protection(self) -> None:
        # K ~ 1100 out of 2048 (0.5 < K/2^m < 0.80) -> ancilla padding prevents overshoot
        domain = self.space.space[:1820]
        target_ranks = set(range(1100))
        marked_masks = {domain[i].bitmask for i in target_ranks}
        res = self.grover.search(
            start_rank=0,
            domain_size=1820,
            predicate=lambda c: c.bitmask in marked_masks,
            shots=512,
            seed=11,
        )
        self.assertTrue(res.ancilla_padded)
        self.assertEqual(res.qubits_used, 12)
        self.assertGreaterEqual(res.marked_probability, 0.80)
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)
        self.assertGreater(len(res.found_configs), 0)

    def test_cl16_4_restricted_constraint_domain(self) -> None:
        # Restrictive dynamic constraint: sum >= 50 on Cl(16,4) -> small K (max sum is 54)
        restricted = ConstraintSystem(space=self.space)
        restricted.add_dynamic_constraint("high_sum", {"min_sum": 50})
        grover_restricted = GroverCombinatorialSearch(
            space=self.space, constraint_system=restricted
        )
        res = grover_restricted.search(start_rank=0, domain_size=1820, shots=512, seed=99)
        self.assertGreater(res.marked_count, 0)
        self.assertLess(res.marked_count, 30)
        self.assertGreaterEqual(res.marked_probability, 0.80)
        self.assertGreater(res.quantum_speedup_factor, 5.0)
        self.assertGreater(len(res.found_configs), 0)
        for cfg in res.found_configs:
            self.assertFalse(restricted.check_config(cfg).failed)
            self.assertGreaterEqual(sum(cfg.indices), 50)

    def test_k_zero_fail_closed_fixed_and_bbht(self) -> None:
        unsat = ConstraintSystem(space=self.space)
        unsat.add_dynamic_constraint("impossible", {"min_sum": 100})
        grover_unsat = GroverCombinatorialSearch(space=self.space, constraint_system=unsat)

        res_fixed = grover_unsat.search(
            start_rank=0, domain_size=256, use_bbht=False, shots=128, seed=42
        )
        self.assertEqual(res_fixed.marked_count, 0)
        self.assertEqual(res_fixed.found_configs, [])
        self.assertEqual(res_fixed.marked_probability, 0.0)
        self.assertEqual(res_fixed.grover_iterations, 0)
        self.assertLess(abs(res_fixed.state_norm - 1.0), 1e-9)

        res_bbht = grover_unsat.search(
            start_rank=0, domain_size=256, use_bbht=True, shots=128, seed=42
        )
        self.assertEqual(res_bbht.marked_count, 0)
        self.assertEqual(res_bbht.found_configs, [])
        self.assertEqual(res_bbht.marked_probability, 0.0)
        # BBHT cap: ceil(4.5 * sqrt(2^9)) = 102 (with 1 ancilla on 256 -> m_eff=9)
        self.assertLessEqual(res_bbht.grover_iterations, math.ceil(4.5 * math.sqrt(512)))
        self.assertLess(abs(res_bbht.state_norm - 1.0), 1e-9)

    def test_bbht_finds_unknown_k_target(self) -> None:
        target = self.space.get_config((0, 3, 7, 15))
        res = self.grover.search(
            start_rank=0,
            domain_size=512,
            predicate=lambda c: c.bitmask == target.bitmask,
            use_bbht=True,
            shots=256,
            seed=123,
        )
        self.assertEqual(res.mode, "bbht")
        self.assertGreaterEqual(len(res.found_configs), 1)
        self.assertTrue(all(c.bitmask == target.bitmask for c in res.found_configs))
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)

    def test_m_domain_le_1(self) -> None:
        # M_domain == 1 (valid)
        res1 = self.grover.search(start_rank=0, domain_size=1, shots=64, seed=5)
        self.assertEqual(res1.domain_size, 1)
        self.assertEqual(res1.qubits_used, 2)  # 1 base + 1 ancilla for P=1.0
        self.assertGreaterEqual(res1.marked_probability, 0.80)
        self.assertEqual(len(res1.found_configs), 1)

        # M_domain == 0 (empty)
        res0 = self.grover.search(start_rank=0, domain_size=0, shots=64, seed=5)
        self.assertEqual(res0.domain_size, 0)
        self.assertEqual(res0.found_configs, [])
        self.assertEqual(res0.marked_probability, 0.0)


# ---------------------------------------------------------------------------
# QAOA Constraint Solver Tests
# ---------------------------------------------------------------------------

class TestQAOAConstraintSolver(unittest.TestCase):
    """Verify QAOA feasibility, approximation_ratio, Hamming filtering, and 32D QUBO."""

    def setUp(self) -> None:
        self.space = ClSpace(n=16, k=4)
        self.constraints = ConstraintSystem(space=self.space)
        self.solver = QAOAConstraintSolver(
            space=self.space, constraint_system=self.constraints, p=2
        )

    def test_m_lt_k_raises_value_error(self) -> None:
        vec = [0.5] * 16
        with self.assertRaises(ValueError):
            self.solver.solve(vec, max_qubits=3)

    def test_qaoa_feasibility_and_approximation_ratio(self) -> None:
        vec = [0.95, 0.90, 0.85, 0.80] + [0.05] * 12
        res = self.solver.solve(vec, shots=1024, seed=42, max_qubits=10)
        self.assertIsInstance(res, QAOAResult)
        self.assertIsNotNone(res.best_config)
        self.assertEqual(set(res.best_config.indices), {0, 1, 2, 3})
        self.assertGreaterEqual(res.approximation_ratio, 0.80)
        self.assertLessEqual(res.approximation_ratio, 1.0)
        self.assertGreater(res.feasible_probability, 0.25)
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)
        for cand in res.valid_candidates:
            self.assertEqual(len(cand.indices), 4)
            self.assertFalse(self.constraints.check_config(cand).failed)

    def test_qaoa_respects_hard_exclusion_constraints(self) -> None:
        constrained = ConstraintSystem(space=self.space)
        constrained.add_dynamic_constraint("exclude_zero", {"excludes": [0]})
        solver = QAOAConstraintSolver(
            space=self.space, constraint_system=constrained, p=2
        )
        # Dim 0 has highest weight, yet must be avoided by QAOA + filtering
        vec = [0.99, 0.92, 0.88, 0.84, 0.80] + [0.05] * 11
        res = solver.solve(vec, shots=1024, seed=42, max_qubits=10)
        self.assertIsNotNone(res.best_config)
        self.assertNotIn(0, res.best_config.indices)
        self.assertFalse(constrained.check_config(res.best_config).failed)

    def test_qaoa_fail_closed_when_all_subproblem_states_infeasible(self) -> None:
        unsat = ConstraintSystem(space=self.space)
        unsat.add_dynamic_constraint("impossible", {"min_sum": 100})
        solver = QAOAConstraintSolver(space=self.space, constraint_system=unsat, p=1)
        res = solver.solve([0.5] * 16, shots=256, seed=42, max_qubits=8)
        self.assertIsNone(res.best_config)
        self.assertEqual(res.valid_candidates, [])
        self.assertEqual(res.feasible_probability, 0.0)

    def test_32d_reduced_qubo_subproblem(self) -> None:
        space32 = _DuckSparseSpace(n=32, k=8)
        cs32 = _DuckConstraintSystem(n=32, k=8, excluded=[0])
        solver32 = QAOAConstraintSolver(space=space32, constraint_system=cs32, p=2)

        vec32 = [0.05] * 32
        # Dim 0 is excluded, dims 1..8 have highest weights among allowed dims
        vec32[0] = 0.99
        for idx in range(1, 12):
            vec32[idx] = 0.95 - 0.04 * idx

        res = solver32.solve(vec32, shots=1024, seed=42, max_qubits=12)
        self.assertIsNotNone(res.best_config)
        self.assertEqual(len(res.best_config.indices), 8)
        self.assertNotIn(0, res.best_config.indices)
        self.assertFalse(cs32.check_config(res.best_config).failed)
        self.assertGreaterEqual(res.approximation_ratio, 0.70)
        self.assertLessEqual(res.approximation_ratio, 1.0)
        self.assertLess(abs(res.state_norm - 1.0), 1e-9)


# ---------------------------------------------------------------------------
# QuantumHyperValidator & Benchmarking Tests
# ---------------------------------------------------------------------------

class TestQuantumHyperValidator(unittest.TestCase):
    """Verify classical parity, fail-closed checks, SHA-256 certs, and speedup benchmark."""

    def setUp(self) -> None:
        self.space = ClSpace(n=16, k=4)
        self.constraints = ConstraintSystem(space=self.space)
        self.classical = HyperValidator(space=self.space, constraints=self.constraints)
        self.qvalidator = QuantumHyperValidator(
            space=self.space, constraint_system=self.constraints
        )

    def test_classical_parity_qaoa_and_grover(self) -> None:
        vec = [0.92, 0.85, 0.78, 0.71] + [0.10] * 12
        req = ValidationRequest(
            agent_id="quantum_parity_agent",
            decision_vector=vec,
            request_id="parity_01",
            timestamp=1700000000.0,
        )
        c_res = self.classical.validate(req)
        q_res_qaoa = self.qvalidator.validate_quantum(req, method="qaoa", seed=42, max_qubits=10)
        q_res_grover = self.qvalidator.validate_quantum(req, method="grover", seed=42)

        self.assertTrue(c_res.is_valid)
        self.assertTrue(q_res_qaoa.is_valid)
        self.assertTrue(q_res_grover.is_valid)
        self.assertEqual(q_res_qaoa.config.bitmask, c_res.config.bitmask)
        self.assertEqual(q_res_grover.config.bitmask, c_res.config.bitmask)
        self.assertTrue(q_res_qaoa.quantum_metrics["classical_parity_verified"])
        self.assertTrue(q_res_grover.quantum_metrics["classical_parity_verified"])
        self.assertLess(abs(q_res_qaoa.quantum_metrics["state_norm"] - 1.0), 1e-9)
        self.assertLess(abs(q_res_grover.quantum_metrics["state_norm"] - 1.0), 1e-9)

    def test_parity_on_constrained_invalid_decision_grover(self) -> None:
        restricted = ConstraintSystem(space=self.space)
        restricted.add_dynamic_constraint("block_dim0", {"excludes": [0]})
        c_val = HyperValidator(space=self.space, constraints=restricted)
        q_val = QuantumHyperValidator(space=self.space, constraint_system=restricted)

        req = ValidationRequest(
            agent_id="blocked_agent",
            decision_vector=[0.95, 0.85, 0.75, 0.65] + [0.05] * 12,
            timestamp=1700000000.0,
        )
        c_res = c_val.validate(req)
        q_res = q_val.validate_quantum(req, method="grover", seed=42)
        self.assertFalse(c_res.is_valid)
        self.assertFalse(q_res.is_valid)
        self.assertIsNone(q_res.config)
        self.assertTrue(q_res.quantum_metrics["classical_parity_verified"])

    def test_fail_closed_on_nan_inf_bool_and_wrong_dim(self) -> None:
        bad_vectors = [
            [float("nan")] + [0.1] * 15,
            [float("inf")] + [0.1] * 15,
            [True, False] + [0.1] * 14,
            [0.5] * 8,
            [0.5] * 20,
        ]
        for method in ("qaoa", "grover"):
            for idx, vec in enumerate(bad_vectors):
                req = ValidationRequest(
                    agent_id=f"bad_{method}_{idx}",
                    decision_vector=vec,  # type: ignore[arg-type]
                    timestamp=1700000000.0,
                )
                res = self.qvalidator.validate_quantum(req, method=method)
                self.assertIsInstance(res, QuantumValidationResult)
                self.assertFalse(res.is_valid)
                self.assertIsNone(res.config)
                self.assertIn("mapping_failed", res.constraints.failed)

    def test_sha256_certificate_integrity(self) -> None:
        req = ValidationRequest(
            agent_id="cert_agent",
            decision_vector=[0.9, 0.8, 0.7, 0.6] + [0.05] * 12,
            request_id="cert_req_01",
            timestamp=1700000000.0,
        )
        res, cert_json = self.qvalidator.validate_with_certificate(
            req, method="qaoa", seed=42, max_qubits=10
        )
        self.assertTrue(res.is_valid)
        self.assertEqual(len(res.cert_hash), 64)
        cert_data = json.loads(cert_json)
        self.assertEqual(cert_data["type"], "daxda_quantum_validation_certificate")
        self.assertEqual(cert_data["result"]["cert_hash"], res.cert_hash)

        recorded_sha = cert_data.pop("certificate_sha256")
        recomputed = hashlib.sha256(
            json.dumps(cert_data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self.assertEqual(recorded_sha, recomputed)

    def test_benchmark_grover_vs_classical_speedup(self) -> None:
        report = self.qvalidator.benchmark_grover_vs_classical(
            domain_size=1024, start_rank=0, shots=512, seed=42
        )
        self.assertEqual(report["domain_size"], 1024)
        self.assertEqual(report["marked_count"], 1)
        self.assertTrue(report["verified_found"])
        self.assertTrue(report["classical_found"])
        self.assertGreaterEqual(report["marked_probability"], 0.80)
        self.assertLess(abs(report["state_norm"] - 1.0), 1e-9)
        self.assertLess(report["oracle_queries"], report["classical_expected_queries"])
        self.assertGreater(report["quantum_speedup_factor"], 20.0)

    def test_validate_quantum_grover_bbht_classical_parity(self) -> None:
        vec = [0.91, 0.84, 0.77, 0.70] + [0.05] * 12
        req = ValidationRequest(
            agent_id="bbht_parity_agent",
            decision_vector=vec,
            request_id="bbht_parity_01",
            timestamp=1700000000.0,
        )
        c_res = self.classical.validate(req)
        q_res = self.qvalidator.validate_quantum(
            req, method="grover", use_bbht=True, shots=256, seed=42
        )
        self.assertTrue(c_res.is_valid)
        self.assertTrue(q_res.is_valid)
        self.assertIsNotNone(q_res.config)
        self.assertEqual(q_res.config.bitmask, c_res.config.bitmask)
        self.assertTrue(q_res.quantum_metrics["classical_parity_verified"])
        self.assertLess(abs(q_res.quantum_metrics["state_norm"] - 1.0), 1e-9)

    def test_cl32_8_default_constraint_system_without_explicit_constraints(self) -> None:
        grover32 = GroverCombinatorialSearch(space=CL32_8)
        solver32 = QAOAConstraintSolver(space=CL32_8, p=2)
        qval32 = QuantumHyperValidator(space=CL32_8)

        self.assertIsInstance(grover32.constraint_system, GeneralizedConstraintSystem)
        self.assertIsInstance(solver32.constraint_system, GeneralizedConstraintSystem)
        self.assertIsInstance(qval32.constraint_system, GeneralizedConstraintSystem)

        # Grover on Cl(32,8) rank window with default constraint_system=None
        g_res = grover32.search(start_rank=0, domain_size=256, shots=128, seed=42)
        self.assertEqual(g_res.marked_count, 256)
        self.assertGreaterEqual(g_res.marked_probability, 0.80)
        self.assertGreater(len(g_res.found_configs), 0)

        # QAOA on Cl(32,8) with default constraint_system=None
        vec32 = [0.95 - 0.03 * i for i in range(12)] + [0.05] * 20
        q_res = solver32.solve(vec32, shots=512, seed=42, max_qubits=12)
        self.assertIsNotNone(q_res.best_config)
        self.assertEqual(len(q_res.best_config.indices), 8)
        self.assertGreaterEqual(q_res.approximation_ratio, 0.70)

        # QuantumHyperValidator on Cl(32,8) for both QAOA and Grover
        req = ValidationRequest(
            agent_id="cl32_8_default_agent",
            decision_vector=vec32,
            request_id="cl32_8_default_01",
            timestamp=1700000000.0,
        )
        res_qaoa = qval32.validate_quantum(req, method="qaoa", max_qubits=12, seed=42)
        res_grover = qval32.validate_quantum(req, method="grover", seed=42)
        self.assertTrue(res_qaoa.is_valid)
        self.assertTrue(res_grover.is_valid)
        self.assertEqual(res_grover.config.indices, tuple(range(8)))
        self.assertTrue(res_grover.quantum_metrics["classical_parity_verified"])


if __name__ == "__main__":
    unittest.main()
