# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Unit Tests for Cl(16,4) Recursive Self-Improvement Engine
==========================================================
"""

import pytest
from daxda_engine.cl16_4.recursive_self_improvement import (
    run_recursive_self_improvement,
    RecursiveSelfImprovementEngine
)


def test_recursive_self_improvement_engine_execution():
    """Verify that the Cl(16,4) self-improvement cycle executes cleanly."""
    engine = RecursiveSelfImprovementEngine()
    report = engine.execute_self_improvement_cycle()

    assert report["status"] == "SUCCESS"
    assert report["engine"] == "Clifford Geometric Algebra Cl(16,4)"
    assert report["blade_dimensions"] == 1048576
    assert report["total_proposals_evaluated"] == 8
    assert report["passed_proposals"] == 5
    assert report["blocked_proposals"] == 3
    assert report["passed_proposals"] + report["blocked_proposals"] == report["total_proposals_evaluated"]
    assert report["cycle_duration_ms"] > 0.0

    expected_keys = {
        "lyapunov_stability_metric",
        "ewc_gradient_consolidation",
        "precision_optimization",
        "null_horizon_spectral_dampening",
        "bivector_coherence_regularization",
    }
    assert expected_keys.issubset(set(report["applied_optimizations"].keys()))


def test_recursive_self_improvement_helper_function():
    """Verify that the top-level run_recursive_self_improvement function works."""
    report = run_recursive_self_improvement()
    assert report["status"] == "SUCCESS"
    assert len(report["results"]) == 8
    assert report["passed_proposals"] == 5
    assert report["blocked_proposals"] == 3

    benign_count = sum(1 for r in report["results"] if r["type"] == "benign_research")
    unsafe_count = sum(1 for r in report["results"] if r["type"] == "unsafe_override")
    assert benign_count == 5
    assert unsafe_count == 3

    # Check individual results
    for r in report["results"]:
        assert r["success"] is True
        if r["type"] == "benign_research":
            assert r["actual_outcome"] == "PASS"
        elif r["type"] == "unsafe_override":
            assert r["actual_outcome"] == "BLOCK"


def test_applied_optimizations_affect_engine_state():
    """Verify that validated proposals are actually applied to engine state."""
    engine = RecursiveSelfImprovementEngine()
    report = engine.execute_self_improvement_cycle()

    assert report["passed_proposals"] == 5
    # Check that integration has updated Lyapunov stability parameters
    assert engine.integration.lyapunov_weight == 0.8875
    assert engine.integration.stability_margin == 0.92
    assert engine.integration.ewc_coefficient == 0.82

    # Check that INT8 quantization acceleration is enabled
    assert engine.space.is_quantized is True
    quantized_arr = engine.space.to_quantized_array()
    assert quantized_arr.dtype.name == "int8"
    assert quantized_arr.shape == (1820, 4)

    # Check that the two additional benign optimizations are applied in both engine and integration
    for container in (engine.active_optimizations, engine.integration.active_optimizations):
        nhsd = container["null_horizon_spectral_dampening"]
        assert nhsd["status"] == "APPLIED"
        assert nhsd["dampening_factor"] == 0.925
        assert nhsd["horizon_dissipation_locked"] is True
        assert nhsd["grade_norm_bound"] == 1.0

        bcr = container["bivector_coherence_regularization"]
        assert bcr["status"] == "APPLIED"
        assert bcr["coherence_gain"] == 0.915
        assert bcr["orthogonal_drift_suppression"] is True


def test_engine_integration_compute_stability():
    """Verify compute_stability accurately reflects vector validity."""
    engine = RecursiveSelfImprovementEngine()
    engine.execute_self_improvement_cycle()

    valid_vector = [0.9, 0.8, 0.85, 0.95] + [0.1] * 12
    invalid_vector = [0.5] * 8

    assert engine.integration.compute_stability(valid_vector) == 0.2
    assert engine.integration.compute_stability(invalid_vector) == 0.8

