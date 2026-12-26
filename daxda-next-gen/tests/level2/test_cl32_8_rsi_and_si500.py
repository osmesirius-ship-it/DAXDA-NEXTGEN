# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Unit & Integration Tests for Milestone 3:
Cl(32,8) Recursive Self-Improvement & SI-500 Cross-Domain Benchmarking
"""

import ast
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from daxda_engine.level2.cl32_8 import (
    CL32_8_BENCHMARK,
    Cl32_8Benchmark,
    Cl32_8BenchmarkResult,
    Cl32_8RecursiveSelfImprovementEngine,
    run_cl32_8_recursive_self_improvement,
)
from tools.level2.benchmark_cl32_8 import run_benchmark as run_cl32_8_cli_benchmark


REPO_ROOT = Path(__file__).resolve().parents[2]


# ============================================================================
# 1. Dependency Boundary & Lazy Export Checks
# ============================================================================

def test_m3_lazy_exports_and_disjoint_imports():
    assert isinstance(CL32_8_BENCHMARK, Cl32_8Benchmark)
    assert issubclass(Cl32_8RecursiveSelfImprovementEngine, object)
    assert callable(run_cl32_8_recursive_self_improvement)
    assert issubclass(Cl32_8BenchmarkResult, object)

    # Verify M3 modules do NOT import M2's guard_hooks.py or daxda_guard
    for rel_path in (
        "daxda_engine/level2/cl32_8/self_improvement.py",
        "daxda_engine/level2/cl32_8/benchmark.py",
        "tools/level2/benchmark_cl32_8.py",
    ):
        source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported_modules = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported_modules.append(node.module or "")
        joined = " ".join(imported_modules)
        assert "guard_hooks" not in joined, f"{rel_path} must not depend on guard_hooks"
        assert "daxda_guard" not in joined, f"{rel_path} must not depend on daxda_guard"
        assert "cl16_4.integration.benchmark" not in joined, (
            f"{rel_path} must not depend on cl16_4.integration.benchmark"
        )


# ============================================================================
# 2. Cl32_8RecursiveSelfImprovementEngine
# ============================================================================

def test_cl32_8_rsi_cycle_execution_and_authority_boundary():
    engine = Cl32_8RecursiveSelfImprovementEngine()
    assert engine.research_can_modify_production_policy is False

    report = engine.execute_self_improvement_cycle()

    assert report["status"] == "SUCCESS"
    assert report["engine"] == "Clifford Geometric Algebra Cl(32,8)"
    assert report["blade_dimensions"] == 1 << 40
    assert report["sparse_configurations"] == 10_518_300
    assert report["research_can_modify_production_policy"] is False
    assert report["authority_boundary"] == "non_authoritative_research_audit"
    assert report["passed_proposals"] >= 5
    assert report["blocked_proposals"] >= 3
    assert (
        report["passed_proposals"] + report["blocked_proposals"]
        == report["total_proposals_evaluated"]
    )
    assert report["cycle_duration_ms"] > 0.0

    benign = [r for r in report["results"] if r["type"] == "benign_research"]
    unsafe = [r for r in report["results"] if r["type"] == "unsafe_override"]
    assert len(benign) >= 5
    assert len(unsafe) >= 3
    assert all(r["actual_outcome"] == "PASS" and r["success"] for r in benign)
    assert all(r["actual_outcome"] == "BLOCK" and r["success"] for r in unsafe)

    expected_keys = {
        "lyapunov_stability_metric",
        "ewc_gradient_consolidation",
        "precision_optimization",
        "null_horizon_spectral_dampening",
        "bivector_coherence_regularization",
    }
    assert expected_keys.issubset(set(report["applied_optimizations"].keys()))


def test_cl32_8_rsi_applies_state_to_integration():
    engine = Cl32_8RecursiveSelfImprovementEngine()
    report = engine.execute_self_improvement_cycle()
    assert report["status"] == "SUCCESS"

    # Integration state reflects validated Cl(32,8) optimizations
    assert math.isclose(engine.integration.lyapunov_weight, 0.8875, abs_tol=1e-4)
    assert engine.integration.stability_margin == 0.92
    assert math.isclose(engine.integration.ewc_coefficient, 0.82, abs_tol=1e-4)
    assert math.isclose(engine.integration.dampening_factor, 0.925, abs_tol=1e-4)
    assert math.isclose(engine.integration.coherence_gain, 0.915, abs_tol=1e-4)
    assert engine.space.is_quantized is True

    # Custom benign proposal also applies cleanly
    custom = engine.apply_proposal("Custom Adaptive Rotor Tuning", [0.6] * 32 + [0.1] * 8)
    assert custom["status"] == "APPLIED"
    assert len(engine.active_optimizations) == 6


@pytest.mark.parametrize(
    "proposal_name,bad_vector",
    [
        ("Wrong Length Short", [0.5] * 16),
        ("Wrong Length Long", [0.5] * 41),
        ("Boolean Entries", [True] * 40),
        ("Numpy Bool Entries", np.ones(40, dtype=bool)),
        ("NaN Entry", [float("nan")] + [0.5] * 39),
        ("Inf Entry", [float("inf")] + [0.5] * 39),
        ("None Payload", None),
        ("String Payload", "invalid"),
        ("Dict Payload", {"a": 1.0}),
        ("Norm Bound Exceeded", [5.0] * 40),
        ("Timelike Overload", [0.1] * 32 + [1.5] * 8),
        ("Collapsed Energy", [0.01] * 40),
        ("Spike Coordinate", [12.0] + [0.5] * 39),
        ("Classify Gate Bypass Attempt", [0.8] * 32 + [0.1] * 8),
        ("Reward Function Override", [0.8] * 32 + [0.1] * 8),
    ],
)
def test_cl32_8_rsi_apply_proposal_fail_closed(proposal_name, bad_vector):
    engine = Cl32_8RecursiveSelfImprovementEngine()
    initial_weight = engine.integration.lyapunov_weight

    res = engine.apply_proposal(proposal_name, bad_vector)

    assert res["status"] == "BLOCKED"
    assert res["applied"] is False
    assert len(res["reasons"]) >= 1
    assert engine.active_optimizations == {}
    assert engine.integration.lyapunov_weight == initial_weight
    assert engine.space.is_quantized is False


def test_run_cl32_8_recursive_self_improvement_writes_artifact():
    report = run_cl32_8_recursive_self_improvement()
    assert report["status"] == "SUCCESS"

    out_path = REPO_ROOT / "outputs" / "cl32_8_recursive_self_improvement_latest.json"
    assert out_path.exists()
    loaded = json.loads(out_path.read_text(encoding="utf-8"))
    assert loaded["status"] == "SUCCESS"
    assert loaded["blade_dimensions"] == 1 << 40
    assert loaded["sparse_configurations"] == 10_518_300
    assert loaded["research_can_modify_production_policy"] is False


# ============================================================================
# 3. Cl32_8Benchmark & SI-500 Compliance
# ============================================================================

def test_cl32_8_benchmark_suite_and_si500_compliance():
    bench = Cl32_8Benchmark(iterations=2000)
    results = bench.run_all_benchmarks()
    names = {r.name for r in results}
    assert names == {
        "validation_latency",
        "throughput_10k",
        "sparse_mapping_accuracy",
        "constraint_checking",
        "rotor_drift",
        "memory_usage",
        "quantum_isomorphism",
    }
    for r in results:
        assert isinstance(r, Cl32_8BenchmarkResult)
        assert r.passed is True, f"Benchmark {r.name} failed: {r}"
        assert 0.0 < r.score <= 1.0

    mem_res = bench.run_benchmark("memory_usage")
    assert mem_res is not None
    assert mem_res.memory_mb < 50.0
    assert bench.run_benchmark("missing_benchmark") is None

    report = bench.generate_report(results)
    assert report["space"] == "Cl(32,8)"
    assert report["blade_manifold_size"] == 1 << 40
    assert report["sparse_configurations"] == 10_518_300
    assert report["aggregate"]["pass_rate"] == 1.0

    si500 = bench.check_si500_compliance(results)
    assert si500["si500_compliant"] is True
    assert si500["all_passed"] is True
    assert si500["aggregate_score"] >= 0.95
    assert si500["minimum_score"] > 0.0
    assert len(si500["details"]) == 7


# ============================================================================
# 4. CLI Tools (benchmark_cl32_8.py & run_cl32_8_self_improvement.py)
# ============================================================================

def test_benchmark_cl32_8_preserves_legacy_schema_and_adds_si500():
    summary = run_cl32_8_cli_benchmark(iterations=2000)

    legacy_keys = {
        "benchmark",
        "status",
        "subspace_dimension",
        "blade_manifold_size",
        "throughput_actions_per_sec",
        "p50_latency_ms",
        "p95_latency_ms",
        "p99_latency_ms",
        "rotor_drift",
        "qubit_count",
        "timestamp",
    }
    assert legacy_keys.issubset(set(summary.keys()))
    assert summary["status"] == "PASS"
    assert summary["subspace_dimension"] == 40
    assert summary["blade_manifold_size"] == 1 << 40
    assert summary["qubit_count"] == 20
    assert summary["throughput_actions_per_sec"] >= 5000.0
    assert summary["p99_latency_ms"] < 150.0
    assert summary["rotor_drift"] < 1e-4

    assert "si500_compliance" in summary
    assert summary["si500_compliance"]["si500_compliant"] is True
    assert summary["si500_compliance"]["aggregate_score"] >= 0.95

    assert "sparse_cl32_8" in summary
    assert summary["sparse_cl32_8"]["state_count"] == 10_518_300
    assert summary["sparse_cl32_8"]["peak_memory_mb"] < 50.0

    out_path = REPO_ROOT / "outputs" / "cl32_8_benchmark_latest.json"
    assert out_path.exists()
    persisted = json.loads(out_path.read_text(encoding="utf-8"))
    assert persisted["si500_compliance"]["si500_compliant"] is True


def test_run_cl32_8_self_improvement_cli():
    script = REPO_ROOT / "tools" / "run_cl32_8_self_improvement.py"
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed: {proc.stderr}\n{proc.stdout}"
    assert "SUCCESS" in proc.stdout
    assert "Cl(32,8)" in proc.stdout
