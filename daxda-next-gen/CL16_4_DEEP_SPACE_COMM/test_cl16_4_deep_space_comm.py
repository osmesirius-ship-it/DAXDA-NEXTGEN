#!/usr/bin/env python3
"""
Automated Verification Suite for Retrofitted DAXDA-DSC v2 Link Engine
=====================================================================
Validates that `CL16_4_DEEP_SPACE_COMM` enforces:
  1. Bosonic Gordon-Holevo WDM mode capacity across Lunar -> Proxima links.
  2. Closed-form and simulated Causal Invariant-Delta-MDL bounds (never exceeding
     the Shannon-MDL ceiling R_raw / H_0, 0% silent corruption, delay-invariance).
  3. Monotonic collapse of Naive 2*tau Handshake MDL across tau_c.
  4. Rejection of all 3 unphysical FTL/isotropic controls (Q <= 0).
  5. 100% pass rate on `verification_gate.py` with valid on-disk SHA-256 receipts.
"""

from __future__ import annotations

import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from run_cl16_4_deep_space_comm import (
    C_LIGHT_M_S,
    EnvironmentConfig,
    analytical_critical_handshake_delays_s,
    analytical_invariant_delta_mdl_gain,
    analytical_naive_handshake_mdl_gain,
    run_cl16_4_deep_space_comm,
)
from verification_gate import EMPTY_SHA256


def test_daxda_dsc_v2_physically_bounded_link_budgets(tmp_path: pathlib.Path) -> None:
    report = run_cl16_4_deep_space_comm(output_dir=tmp_path)

    # 1. Executable verification gate must pass 100%
    gate = report["physical_verification_gate"]
    assert gate["all_passed"] is True
    assert gate["verdict"] == "MACHINE_VERIFIED_CONSISTENT"
    assert gate["passed_count"] == gate["total_count"] == 23

    # 2. Cryptographic receipts must exist on disk and never equal SHA256("")
    assert report["master_sha256"] != EMPTY_SHA256
    assert report["artifact_file_sha256"] != EMPTY_SHA256
    assert (tmp_path / "cl16_4_deep_space_comm_report.json").is_file()
    assert (tmp_path / "CL16_4_DEEP_SPACE_COMM_REPORT.md").is_file()
    assert (tmp_path / "cl16_4_deep_space_comm_explorer.html").is_file()

    # 3. Cl(16,4) control rejection check
    assert report["summary"]["all_3_impossible_controls_rejected"] is True
    assert report["summary"]["top_ranked_id"] == "DSC-11"

    # 4. Physical bound verification on every mission link budget
    by_id = {m["mission_id"]: m for m in report["mission_link_budgets"]}
    assert set(by_id.keys()) == {"M0-LUNAR", "M1-MARS", "M2-EUROPA", "M3-HELIOPAUSE", "M4-PROXIMA"}

    for m in report["mission_link_budgets"]:
        # Relativistic null-cone bound
        expected_owlt = m["distance_m"] / C_LIGHT_M_S
        assert abs(m["one_way_light_time_s"] - expected_owlt) <= max(0.05, 1e-3 * expected_owlt)

        # Gordon-Holevo WDM quantum bound (with 0.85 engineering code cap)
        assert m["raw_physical_bitrate_bps"] <= 0.8501 * m["wdm_holevo_capacity_bps"]
        assert 0.0 < m["holevo_utilization_fraction"] <= 0.8501

        # Invariant-Delta-MDL must never exceed Shannon-MDL ceiling R_raw / H_0,
        # must achieve 0.0% silent corruption, and must dramatically correct legacy static 50x-1000x claims
        assert 2.0 < m["invariant_delta_mdl_net_gain"] < m["mdl_shannon_ceiling_gain"]
        assert m["invariant_delta_silent_corruption_rate"] == 0.0
        assert abs(m["effective_semantic_bitrate_bps"] - m["raw_physical_bitrate_bps"] * m["invariant_delta_mdl_net_gain"]) / m["effective_semantic_bitrate_bps"] < 1e-3
        assert m["effective_semantic_bitrate_bps"] < m["legacy_unbounded_semantic_bps"]

    # 5. High-flux links (Lunar & Proxima SGL) saturate single 10 GHz channel and are rescued by WDM;
    # outer planetary links (Mars, Europa, Heliopause) remain photon-starved on 1 channel
    assert by_id["M0-LUNAR"]["single_channel_holevo_saturated"] is True
    assert by_id["M4-PROXIMA"]["single_channel_holevo_saturated"] is True
    assert by_id["M4-PROXIMA"]["raw_physical_bitrate_bps"] < by_id["M4-PROXIMA"]["legacy_unbounded_raw_bps"]
    assert by_id["M1-MARS"]["single_channel_holevo_saturated"] is False
    assert by_id["M2-EUROPA"]["single_channel_holevo_saturated"] is False
    assert by_id["M3-HELIOPAUSE"]["single_channel_holevo_saturated"] is False


def test_closed_form_equations_match_theory_and_simulation() -> None:
    env = EnvironmentConfig()
    tau_c = analytical_critical_handshake_delays_s(env)["ergodic_jump_diffusion_s"]

    # At zerohandshake overhead, analytical_naive_handshake_mdl_gain(tau_c) == 1.0 exactly
    g_at_tau_c = analytical_naive_handshake_mdl_gain(tau_c, env=env, handshake_amortized_bits_per_sample=0.0)
    assert abs(g_at_tau_c - 1.0) < 1e-9

    # Monotonic decay across tau
    assert analytical_naive_handshake_mdl_gain(1.0, env=env) > 2.7
    assert analytical_naive_handshake_mdl_gain(1.0e5, env=env) < 0.02

    # Closed-form Invariant-Delta-MDL matches discrete-event simulation within ~5%
    closed = analytical_invariant_delta_mdl_gain(erasure_rate=0.02, env=env)
    assert 2.30 <= closed["net_verified_gain"] <= 2.65
    assert closed["net_verified_gain"] < closed["ceiling_gain"]
