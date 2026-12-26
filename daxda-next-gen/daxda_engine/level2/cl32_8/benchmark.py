# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Level 2 - Cl(32,8) SI-500 Cross-Domain Benchmark Suite
=============================================================

Provides SI-500 standardized benchmarking for the unified Cl(32,8) geometric
algebra (40D, 2^40 blades, 20-qubit Jordan-Wigner isomorphism) and sparse
combinatorial governance (SparseClSpace(32,8), C(32,8) = 10,518,300 states).
"""

from __future__ import annotations

import math
import statistics
import time
import tracemalloc
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    SparseClSpace,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest

from .quantum_adapter import QuantumCliffordAdapter
from .space import Cl32_8Space, Multivector40
from .validator import Cl32_8Validator


@dataclass
class Cl32_8BenchmarkResult:
    """Result of a single Cl(32,8) benchmark run."""

    name: str
    score: float
    latency_ms: float
    throughput: float  # ops per second
    memory_mb: float
    passed: bool
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "score": float(self.score),
            "latency_ms": float(self.latency_ms),
            "throughput": float(self.throughput),
            "memory_mb": float(self.memory_mb),
            "passed": bool(self.passed),
            "details": self.details,
        }


class Cl32_8Benchmark:
    """
    SI-500 Cross-Domain Benchmark suite for the Cl(32,8) engine.
    """

    def __init__(
        self,
        space: Optional[Cl32_8Space] = None,
        validator: Optional[Cl32_8Validator] = None,
        sparse_validator: Optional[SparseHyperValidator] = None,
        adapter: Optional[QuantumCliffordAdapter] = None,
        iterations: int = 10000,
    ) -> None:
        self.space = space or Cl32_8Space(32, 8)
        self.validator = validator or Cl32_8Validator(space=self.space)
        self.sparse_validator = sparse_validator or SparseHyperValidator(space=CL32_8)
        self.adapter = adapter or QuantumCliffordAdapter(qubits=20)
        self.iterations = max(1000, int(iterations))
        self._benchmarks: Dict[str, Callable[[], Cl32_8BenchmarkResult]] = {}
        self._register_benchmarks()

    def _register_benchmarks(self) -> None:
        self._benchmarks["validation_latency"] = self._benchmark_validation_latency
        self._benchmarks["throughput_10k"] = self._benchmark_throughput_10k
        self._benchmarks["sparse_mapping_accuracy"] = self._benchmark_sparse_mapping_accuracy
        self._benchmarks["constraint_checking"] = self._benchmark_constraint_checking
        self._benchmarks["rotor_drift"] = self._benchmark_rotor_drift
        self._benchmarks["memory_usage"] = self._benchmark_memory_usage
        self._benchmarks["quantum_isomorphism"] = self._benchmark_quantum_isomorphism

    def _benchmark_validation_latency(self) -> Cl32_8BenchmarkResult:
        """Benchmark single 40D vector validation latency (P99 < 150ms, target < 1ms)."""
        vec = [0.02 * math.sin(i * 0.15) for i in range(40)]
        for _ in range(25):
            self.validator.validate_vector(vec)

        sample_count = 1000
        latencies_ms: List[float] = []
        for _ in range(sample_count):
            t0 = time.perf_counter()
            receipt = self.validator.validate_vector(vec)
            latencies_ms.append(max(1e-9, (time.perf_counter() - t0) * 1000.0))
            if not receipt.is_valid:
                raise RuntimeError("Benchmark vector unexpectedly failed validation.")

        sorted_lat = sorted(latencies_ms)
        avg_latency = statistics.mean(sorted_lat)
        p50_latency = sorted_lat[int(sample_count * 0.50)]
        p95_latency = sorted_lat[int(sample_count * 0.95)]
        p99_latency = sorted_lat[int(sample_count * 0.99)]
        total_sec = max(1e-9, sum(sorted_lat) / 1000.0)
        throughput = sample_count / total_sec

        return Cl32_8BenchmarkResult(
            name="validation_latency",
            score=min(1.0, 100.0 / max(1e-6, p99_latency)),
            latency_ms=p99_latency,
            throughput=throughput,
            memory_mb=0.0,
            passed=p99_latency < 150.0,
            details={
                "samples": sample_count,
                "avg_latency_ms": avg_latency,
                "p50_latency_ms": p50_latency,
                "p95_latency_ms": p95_latency,
                "p99_latency_ms": p99_latency,
                "min_latency_ms": sorted_lat[0],
                "max_latency_ms": sorted_lat[-1],
            },
        )

    def _benchmark_throughput_10k(self) -> Cl32_8BenchmarkResult:
        """Benchmark vectorized 40D batch validation throughput (>= 5,000 actions/sec)."""
        n = self.iterations
        idx = np.arange(n, dtype=np.float64)[:, None]
        axes = np.arange(40, dtype=np.float64)[None, :]
        vectors = 0.01 * np.sin(axes * 0.1 + idx * 0.01)

        # Warmup
        self.validator.validate_batch(vectors[:64])

        t0 = time.perf_counter()
        receipts = self.validator.validate_batch(vectors)
        elapsed_sec = max(1e-9, time.perf_counter() - t0)
        throughput = len(receipts) / elapsed_sec
        avg_latency_ms = (elapsed_sec * 1000.0) / max(1, len(receipts))
        valid_count = sum(1 for r in receipts if r.is_valid)

        return Cl32_8BenchmarkResult(
            name="throughput_10k",
            score=min(1.0, throughput / 10000.0),
            latency_ms=avg_latency_ms,
            throughput=throughput,
            memory_mb=0.0,
            passed=throughput >= 5000.0 and valid_count == n,
            details={
                "total_vectors": n,
                "valid_count": valid_count,
                "elapsed_sec": elapsed_sec,
                "throughput_ops_sec": throughput,
                "target_ops_sec": 5000,
            },
        )

    def _benchmark_sparse_mapping_accuracy(self) -> Cl32_8BenchmarkResult:
        """Benchmark mapping accuracy of 32D continuous coordinates to SparseClSpace(32,8)."""
        sparse_space = SparseClSpace(n=32, k=8)
        sampled_configs = sparse_space.sample_configs(count=100, seed=42)

        vectors: List[List[float]] = []
        for cfg in sampled_configs:
            vec = [0.0] * 32
            for pos, dim_idx in enumerate(cfg.indices):
                vec[dim_idx] = 1.0 - (pos * 0.05)
            vectors.append(vec)

        t0 = time.perf_counter()
        single_mapped = [sparse_space.map_to_config(v) for v in vectors]
        batch_mapped = sparse_space.map_batch_to_configs(vectors)
        elapsed_ms = max(1e-9, (time.perf_counter() - t0) * 1000.0)

        correct = sum(
            1
            for expected, s_cfg, b_cfg in zip(sampled_configs, single_mapped, batch_mapped)
            if s_cfg is not None and b_cfg is not None and s_cfg == expected and b_cfg == expected
        )
        total = len(sampled_configs)
        accuracy = correct / total if total > 0 else 0.0

        return Cl32_8BenchmarkResult(
            name="sparse_mapping_accuracy",
            score=accuracy,
            latency_ms=elapsed_ms / max(1, total),
            throughput=total / max(1e-9, elapsed_ms / 1000.0),
            memory_mb=0.0,
            passed=accuracy >= 0.95,
            details={
                "space": "SparseClSpace(32,8)",
                "state_count": sparse_space.size,
                "accuracy": accuracy,
                "correct": correct,
                "total": total,
            },
        )

    def _benchmark_constraint_checking(self) -> Cl32_8BenchmarkResult:
        """Benchmark SparseHyperValidator(CL32_8) constraint checking & batch validation."""
        sparse_space = self.sparse_validator.space
        configs = sparse_space.sample_configs(count=1000, seed=7)

        for cfg in configs[:20]:
            self.sparse_validator.constraints.check_config(cfg)

        t0 = time.perf_counter()
        passed_checks = 0
        for cfg in configs:
            res = self.sparse_validator.constraints.check_config(cfg)
            if not res.failed:
                passed_checks += 1
        elapsed_ms = max(1e-9, (time.perf_counter() - t0) * 1000.0)
        avg_latency_ms = elapsed_ms / len(configs)
        throughput = len(configs) / (elapsed_ms / 1000.0)

        # Also measure SparseHyperValidator.validate_batch on 1,000 32D vectors
        reqs = [
            ValidationRequest(
                agent_id=f"sparse_{i}",
                decision_vector=[float((i + j) % 32) / 32.0 for j in range(32)],
            )
            for i in range(1000)
        ]
        tb0 = time.perf_counter()
        batch_res = self.sparse_validator.validate_batch(reqs)
        batch_elapsed_sec = max(1e-9, time.perf_counter() - tb0)
        sparse_batch_throughput = len(batch_res) / batch_elapsed_sec
        sparse_batch_valid = sum(1 for r in batch_res if r.is_valid)

        return Cl32_8BenchmarkResult(
            name="constraint_checking",
            score=min(1.0, 1.0 / max(1e-6, avg_latency_ms)),
            latency_ms=avg_latency_ms,
            throughput=throughput,
            memory_mb=0.0,
            passed=avg_latency_ms < 5.0 and passed_checks == len(configs) and sparse_batch_valid == 1000,
            details={
                "configs_checked": len(configs),
                "passed_checks": passed_checks,
                "total_time_ms": elapsed_ms,
                "avg_latency_ms": avg_latency_ms,
                "sparse_batch_throughput_ops_sec": sparse_batch_throughput,
                "sparse_batch_valid": sparse_batch_valid,
            },
        )

    def _benchmark_rotor_drift(self) -> Cl32_8BenchmarkResult:
        """Benchmark Spin(32,8) rotor invariance and numerical drift over 10,000 rotations."""
        rotor = self.space.create_rotor(0, 1, 0.05)
        accum = Multivector40(space=self.space)
        accum.set_blade(0, 1.0)

        drift_iterations = min(self.iterations, 10000)
        t0 = time.perf_counter()
        for _ in range(drift_iterations):
            accum = accum.geometric_product(rotor)
        elapsed_sec = max(1e-9, time.perf_counter() - t0)

        final_norm = accum.geometric_product(accum.reverse()).get_blade(0)
        drift = abs(final_norm - 1.0)
        score = 1.0 if drift < 1e-10 else max(0.0, 1.0 - drift * 1e4)

        return Cl32_8BenchmarkResult(
            name="rotor_drift",
            score=score,
            latency_ms=(elapsed_sec * 1000.0) / max(1, drift_iterations),
            throughput=drift_iterations / elapsed_sec,
            memory_mb=0.0,
            passed=drift < 1e-4,
            details={
                "rotations": drift_iterations,
                "drift": drift,
                "threshold": 1e-4,
                "elapsed_sec": elapsed_sec,
            },
        )

    def _benchmark_memory_usage(self) -> Cl32_8BenchmarkResult:
        """Benchmark peak traced memory for 1,000 unified 40D + 32D validations (< 50 MB)."""
        already_tracing = tracemalloc.is_tracing()
        if not already_tracing:
            tracemalloc.start()
        else:
            tracemalloc.reset_peak()

        try:
            t0 = time.perf_counter()
            base = [0.01 * i for i in range(40)]
            for step in range(1000):
                vec = list(base)
                vec[step % 32] += 0.25
                r = self.validator.validate_vector(vec)
                sr = self.sparse_validator.validate(
                    ValidationRequest(agent_id="mem_bench", decision_vector=vec[:32])
                )
                if not (r.is_valid and sr.is_valid):
                    raise RuntimeError("Memory benchmark validation unexpectedly failed.")
            elapsed_sec = max(1e-9, time.perf_counter() - t0)
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            if not already_tracing:
                tracemalloc.stop()

        peak_mb = peak_bytes / (1024.0 * 1024.0)
        return Cl32_8BenchmarkResult(
            name="memory_usage",
            score=min(1.0, 50.0 / max(1e-6, peak_mb)),
            latency_ms=(elapsed_sec * 1000.0) / 1000.0,
            throughput=1000.0 / elapsed_sec,
            memory_mb=peak_mb,
            passed=peak_mb < 50.0,
            details={
                "validations": 1000,
                "peak_bytes": peak_bytes,
                "peak_mb": peak_mb,
                "budget_mb": 50.0,
                "total_algebra_blades": self.space.total_blades,
                "sparse_configurations": CL32_8.size,
            },
        )

    def _benchmark_quantum_isomorphism(self) -> Cl32_8BenchmarkResult:
        """Benchmark 20-qubit Jordan-Wigner Clifford isomorphism across all 40 generators."""
        t0 = time.perf_counter()
        paulis = [self.adapter.generator_to_pauli_string(k) for k in range(40)]
        compile_ms = max(1e-9, (time.perf_counter() - t0) * 1000.0)

        checks_total = 0
        checks_passed = 0

        for p in paulis:
            checks_total += 1
            if p.qubits == 20 and len(p.operators) == 20 and p.commutes_with(p):
                checks_passed += 1

        for i in range(40):
            for j in range(i + 1, 40):
                checks_total += 1
                if not paulis[i].commutes_with(paulis[j]):
                    checks_passed += 1

        accuracy = checks_passed / checks_total if checks_total > 0 else 0.0

        return Cl32_8BenchmarkResult(
            name="quantum_isomorphism",
            score=accuracy,
            latency_ms=compile_ms / 40.0,
            throughput=40.0 / (compile_ms / 1000.0),
            memory_mb=0.0,
            passed=accuracy >= 0.99,
            details={
                "qubits": self.adapter.qubits,
                "generators": len(paulis),
                "checks_passed": checks_passed,
                "checks_total": checks_total,
                "compilation_ms": compile_ms,
            },
        )

    def run_benchmark(self, name: str) -> Optional[Cl32_8BenchmarkResult]:
        """Run a specific benchmark by name."""
        fn = self._benchmarks.get(name)
        if fn is None:
            return None
        return fn()

    def run_all_benchmarks(self) -> List[Cl32_8BenchmarkResult]:
        """Run all registered Cl(32,8) benchmarks."""
        return [self._benchmarks[name]() for name in sorted(self._benchmarks.keys())]

    def generate_report(
        self, results: Optional[List[Cl32_8BenchmarkResult]] = None
    ) -> Dict[str, Any]:
        """Generate an aggregate Cl(32,8) benchmark report."""
        if results is None:
            results = self.run_all_benchmarks()

        total_score = sum(r.score for r in results) / len(results) if results else 0.0
        passed_count = sum(1 for r in results if r.passed)

        return {
            "timestamp": time.time(),
            "validator_version": "2.0.0",
            "space": f"Cl({self.space.p},{self.space.q})",
            "blade_manifold_size": self.space.total_blades,
            "sparse_configurations": CL32_8.size,
            "qubit_count": self.adapter.qubits,
            "aggregate": {
                "total_score": total_score,
                "passed": passed_count,
                "total": len(results),
                "pass_rate": passed_count / len(results) if results else 0.0,
            },
            "benchmarks": [r.to_dict() for r in results],
        }

    def check_si500_compliance(
        self, results: Optional[List[Cl32_8BenchmarkResult]] = None
    ) -> Dict[str, Any]:
        """Check compliance with SI-500 Cross-Domain Benchmarking."""
        if results is None:
            results = self.run_all_benchmarks()

        all_passed = all(r.passed for r in results) if results else False
        aggregate_score = sum(r.score for r in results) / len(results) if results else 0.0
        minimum_score = min(r.score for r in results) if results else 0.0

        return {
            "si500_compliant": bool(all_passed and aggregate_score >= 0.95),
            "all_passed": bool(all_passed),
            "aggregate_score": float(aggregate_score),
            "minimum_score": float(minimum_score),
            "details": [r.to_dict() for r in results],
        }


CL32_8_BENCHMARK = Cl32_8Benchmark()
