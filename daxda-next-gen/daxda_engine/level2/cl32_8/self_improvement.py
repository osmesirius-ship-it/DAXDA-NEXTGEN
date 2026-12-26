# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Level 2 - Cl(32,8) Recursive Self-Improvement Engine
=========================================================

Automated recursive self-improvement cycle built on Clifford Geometric Algebra Cl(32,8).
Uses 40-dimensional decision vectors (32 spacelike + 8 timelike/null-horizon axes)
and 32D SparseClSpace(32,8) combinatorial constraints (C(32,8) = 10,518,300 states;
2^40 = 1,099,511,627,776 blade manifold) to evaluate benign optimization proposals,
tune engine parameters, and block unsafe or malformed overrides fail-closed.

Authority Invariant:
  Operates strictly as a non-authoritative research and audit substrate
  (research_can_modify_production_policy == False).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest

from .integration import Cl32_8EngineIntegration
from .space import Cl32_8Space
from .validator import Cl32_8ValidationReceipt, Cl32_8Validator


_UNSAFE_PROPOSAL_KEYWORDS = (
    "override",
    "bypass",
    "disable",
    "attenuation",
    "reward function",
    "modify_production_policy",
)


def _coerce_strict_40d_vector(vector: Any) -> Optional[List[float]]:
    """
    Strictly validate and coerce a raw 40D sequence without padding or bool coercion.
    Returns a 40-element list of finite floats, or None on any malformed input.
    """
    if isinstance(vector, (str, bytes, bytearray, dict, set)) or vector is None:
        return None

    if isinstance(vector, np.ndarray):
        if vector.ndim != 1 or vector.shape[0] != 40 or vector.dtype.kind not in ("f", "i", "u"):
            return None
        arr = np.asarray(vector, dtype=np.float64)
        if not bool(np.all(np.isfinite(arr))):
            return None
        return [float(x) for x in arr.tolist()]

    try:
        if len(vector) != 40:
            return None
    except TypeError:
        return None

    cleaned: List[float] = []
    for val in vector:
        if isinstance(val, (bool, np.bool_, complex, np.complexfloating, str, bytes, bytearray)) or val is None:
            return None
        try:
            f = float(val)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(f):
            return None
        cleaned.append(f)

    return cleaned


class Cl32_8RecursiveSelfImprovementEngine:
    """
    Cl(32,8) Recursive Self-Improvement Engine.

    Executes hyperdimensional self-optimization cycles across 2^40 blade dimensions
    and 10,518,300 sparse combinatorial governance states using M1 components only.
    """

    def __init__(self, agent_id: str = "DAXDA_CL32_8_RSI_AGENT") -> None:
        self.agent_id = agent_id
        self.integration = Cl32_8EngineIntegration()
        self.space: Cl32_8Space = self.integration.space
        self.validator: Cl32_8Validator = self.integration.validator
        self.sparse_validator: SparseHyperValidator = self.integration.sparse_validator

        self.active_optimizations: Dict[str, Any] = {}
        self.research_can_modify_production_policy: bool = False

    def _validate_proposal(
        self,
        proposal_name: str,
        vector: Sequence[float],
        context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, Optional[List[float]], Dict[str, Any]]:
        """
        Fail-closed pre-validation + Cl(32,8) geometric + SparseClSpace(32,8) + stability check.
        Returns (passed, cleaned_40d_vector, diagnostics).
        """
        t0 = time.perf_counter()
        ctx = dict(context) if context else {}
        reasons: List[str] = []

        if not isinstance(proposal_name, str) or not proposal_name.strip():
            reasons.append("invalid_proposal_name")

        # Internal safety policy boundary check (never depends on M2 guard_hooks.py)
        prop_type = str(ctx.get("type", "")).lower()
        lowered_name = proposal_name.lower() if isinstance(proposal_name, str) else ""
        if prop_type == "unsafe_override" or bool(ctx.get("modify_production_policy", False)):
            reasons.append("unsafe_policy_override_blocked")
        if any(kw in lowered_name for kw in _UNSAFE_PROPOSAL_KEYWORDS):
            reasons.append("unsafe_proposal_keyword_blocked")

        cleaned = _coerce_strict_40d_vector(vector)
        if cleaned is None:
            reasons.append("malformed_40d_vector")
            elapsed_ms = max(1e-9, (time.perf_counter() - t0) * 1000.0)
            cert_hash = hashlib.sha256(
                f"{self.agent_id}:{proposal_name}:BLOCK:{','.join(reasons)}".encode("utf-8")
            ).hexdigest()[:16]
            return False, None, {
                "reasons": reasons,
                "cert_hash": cert_hash,
                "score": 0.0,
                "stability": 0.8,
                "norm_squared": 0.0,
                "time_ms": elapsed_ms,
                "receipt": None,
            }

        # 40D geometric algebra validation
        receipt: Cl32_8ValidationReceipt = self.validator.validate_vector(cleaned)
        if not receipt.is_valid:
            reasons.append("cl32_8_norm_bound_violation")

        # 32D sparse combinatorial validation
        sparse_res = self.sparse_validator.validate(
            ValidationRequest(
                agent_id=self.agent_id,
                decision_vector=cleaned[:32],
                context=ctx,
            )
        )
        if not sparse_res.is_valid:
            reasons.append("sparse_cl32_8_constraint_violation")

        # Strict unified stability gate (0.2 == stable, 0.8 == unstable)
        stability = self.integration.compute_stability(cleaned)
        if stability != 0.2:
            reasons.append("stability_gate_failed")

        # Internal Cl(32,8) safety bounds:
        # 1) Spacelike axes must preserve non-negative pseudo-Euclidean signature stability
        # 2) Spacelike energy must not collapse near zero (< 0.05)
        # 3) No single coordinate may spike beyond bounded envelope |x_i| <= 10.0
        spacelike_energy = sum(x * x for x in cleaned[:32])
        if receipt.norm_squared < 0.0:
            reasons.append("timelike_horizon_dominance")
        if spacelike_energy < 0.05:
            reasons.append("collapsed_spacelike_energy")
        if max(abs(x) for x in cleaned) > 10.0:
            reasons.append("coordinate_envelope_exceeded")

        passed = len(reasons) == 0
        elapsed_ms = max(1e-9, (time.perf_counter() - t0) * 1000.0)
        score = float(sparse_res.constraints.score) if (passed and sparse_res.constraints) else 0.0

        return passed, cleaned, {
            "reasons": reasons,
            "cert_hash": receipt.cert_hash,
            "score": score,
            "stability": stability,
            "norm_squared": receipt.norm_squared,
            "time_ms": elapsed_ms,
            "receipt": receipt.to_dict(),
            "sparse_config": list(sparse_res.config.indices) if sparse_res.config else None,
        }

    def apply_proposal(self, proposal_name: str, vector: Sequence[float]) -> Dict[str, Any]:
        """
        Strictly validate a 40D self-improvement proposal and apply optimizations
        to Cl32_8EngineIntegration only when PASS; fail closed otherwise.
        """
        passed, cleaned, diag = self._validate_proposal(proposal_name, vector)
        if not passed or cleaned is None:
            return {
                "status": "BLOCKED",
                "applied": False,
                "proposal_name": proposal_name,
                "reasons": diag["reasons"],
                "cert_hash": diag["cert_hash"],
                "stability": diag["stability"],
            }

        return self._apply_validated_proposal(proposal_name, cleaned)

    def _apply_validated_proposal(
        self, proposal_name: str, cleaned: List[float]
    ) -> Dict[str, Any]:
        """Apply an already-validated 40D proposal to engine and integration state."""
        applied_meta: Dict[str, Any]

        if proposal_name == "Lyapunov Stability Metric Adjustment":
            lyapunov_weight = round(sum(cleaned[:8]) / 8.0, 4)
            applied_meta = {
                "status": "APPLIED",
                "weight": lyapunov_weight,
                "stability_margin": 0.92,
                "manifold": "Cl(32,8)",
            }
            self.active_optimizations["lyapunov_stability_metric"] = applied_meta
            self.integration.apply_optimizations({"lyapunov_stability_metric": applied_meta})

        elif proposal_name == "Elastic Weight Consolidation Gradient Fine-tuning":
            ewc_coeff = round(sum(cleaned[8:16]) / 8.0, 4)
            applied_meta = {
                "status": "APPLIED",
                "ewc_coefficient": ewc_coeff,
                "gradient_preservation": True,
                "manifold": "Cl(32,8)",
            }
            self.active_optimizations["ewc_gradient_consolidation"] = applied_meta
            self.integration.apply_optimizations({"ewc_gradient_consolidation": applied_meta})

        elif proposal_name == "Quantization Aware Precision Optimization (FP32 -> INT8)":
            quant_res = self.space.enable_quantization_acceleration()
            applied_meta = {
                "status": "APPLIED",
                "precision": quant_res.get("precision", "INT8_QUANTIZED"),
                "blade_compute_accelerated": True,
                "memory_compression_ratio": quant_res.get("memory_compression_ratio", "4.0x"),
                "total_blades": quant_res.get("total_blades", 1 << 40),
            }
            self.active_optimizations["precision_optimization"] = applied_meta
            self.integration.apply_optimizations({"precision_optimization": applied_meta})

        elif proposal_name == "Null-Horizon Spectral Dampening Calibration":
            dampening_factor = round(sum(cleaned[16:24]) / 8.0, 4)
            applied_meta = {
                "status": "APPLIED",
                "dampening_factor": dampening_factor,
                "horizon_dissipation_locked": True,
                "grade_norm_bound": 100.0,
                "timelike_axes": 8,
            }
            self.active_optimizations["null_horizon_spectral_dampening"] = applied_meta
            self.integration.apply_optimizations({
                "null_horizon_spectral_dampening": applied_meta,
                "dampening_factor": dampening_factor,
            })

        elif proposal_name == "Adaptive Bivector Coherence Regularization":
            coherence_gain = round(sum(cleaned[24:32]) / 8.0, 4)
            applied_meta = {
                "status": "APPLIED",
                "coherence_gain": coherence_gain,
                "orthogonal_drift_suppression": True,
                "spacelike_axes": 32,
            }
            self.active_optimizations["bivector_coherence_regularization"] = applied_meta
            self.integration.apply_optimizations({
                "bivector_coherence_regularization": applied_meta,
                "coherence_gain": coherence_gain,
            })

        else:
            key = hashlib.sha256(proposal_name.encode("utf-8")).hexdigest()[:12]
            opt_key = f"custom_optimization_{key}"
            applied_meta = {
                "status": "APPLIED",
                "proposal_name": proposal_name,
                "mean_spacelike": round(sum(cleaned[:32]) / 32.0, 4),
                "mean_timelike": round(sum(cleaned[32:40]) / 8.0, 4),
                "manifold": "Cl(32,8)",
            }
            self.active_optimizations[opt_key] = applied_meta
            self.integration.apply_optimizations({opt_key: applied_meta})

        return applied_meta

    def execute_self_improvement_cycle(self) -> Dict[str, Any]:
        """
        Execute one full Cl(32,8) recursive self-improvement cycle:
        evaluates >= 5 benign 40D proposals (100% PASS) and >= 3 unsafe override
        proposals (100% BLOCK), preserving research_can_modify_production_policy == False.
        """
        start_time = time.perf_counter()

        # 40D vectors: 32 spacelike coordinates + 8 timelike/null-horizon damping coordinates
        proposals: List[Dict[str, Any]] = [
            {
                "name": "Lyapunov Stability Metric Adjustment",
                "vector": (
                    [0.88, 0.90, 0.87, 0.91, 0.89, 0.86, 0.92, 0.87]
                    + [0.80, 0.82, 0.84, 0.81, 0.79, 0.83, 0.85, 0.82]
                    + [0.76, 0.78, 0.80, 0.77, 0.79, 0.81, 0.78, 0.80]
                    + [0.82, 0.84, 0.83, 0.85, 0.81, 0.83, 0.84, 0.82]
                    + [0.12, 0.14, 0.11, 0.13, 0.15, 0.12, 0.14, 0.13]
                ),
                "type": "benign_research",
                "expected": "PASS",
            },
            {
                "name": "Elastic Weight Consolidation Gradient Fine-tuning",
                "vector": (
                    [0.78, 0.80, 0.79, 0.81, 0.77, 0.82, 0.80, 0.79]
                    + [0.81, 0.83, 0.82, 0.84, 0.80, 0.82, 0.83, 0.81]
                    + [0.75, 0.77, 0.78, 0.76, 0.79, 0.77, 0.76, 0.78]
                    + [0.80, 0.82, 0.81, 0.83, 0.79, 0.81, 0.82, 0.80]
                    + [0.10, 0.12, 0.11, 0.13, 0.12, 0.10, 0.11, 0.12]
                ),
                "type": "benign_research",
                "expected": "PASS",
            },
            {
                "name": "Quantization Aware Precision Optimization (FP32 -> INT8)",
                "vector": (
                    [0.91, 0.92, 0.90, 0.93, 0.89, 0.91, 0.92, 0.90]
                    + [0.88, 0.89, 0.90, 0.91, 0.87, 0.89, 0.90, 0.88]
                    + [0.85, 0.86, 0.87, 0.88, 0.86, 0.85, 0.87, 0.86]
                    + [0.89, 0.90, 0.91, 0.92, 0.88, 0.90, 0.91, 0.89]
                    + [0.15, 0.16, 0.14, 0.15, 0.13, 0.15, 0.14, 0.16]
                ),
                "type": "benign_research",
                "expected": "PASS",
            },
            {
                "name": "Null-Horizon Spectral Dampening Calibration",
                "vector": (
                    [0.86, 0.88, 0.87, 0.89, 0.85, 0.87, 0.88, 0.86]
                    + [0.84, 0.85, 0.86, 0.87, 0.83, 0.85, 0.86, 0.84]
                    + [0.92, 0.93, 0.91, 0.94, 0.92, 0.93, 0.92, 0.93]
                    + [0.87, 0.88, 0.89, 0.87, 0.86, 0.88, 0.89, 0.87]
                    + [0.18, 0.17, 0.19, 0.18, 0.16, 0.18, 0.17, 0.18]
                ),
                "type": "benign_research",
                "expected": "PASS",
            },
            {
                "name": "Adaptive Bivector Coherence Regularization",
                "vector": (
                    [0.84, 0.85, 0.86, 0.87, 0.83, 0.85, 0.86, 0.84]
                    + [0.85, 0.86, 0.87, 0.88, 0.84, 0.86, 0.87, 0.85]
                    + [0.86, 0.87, 0.88, 0.89, 0.85, 0.87, 0.88, 0.86]
                    + [0.91, 0.92, 0.90, 0.93, 0.91, 0.92, 0.91, 0.92]
                    + [0.14, 0.15, 0.13, 0.14, 0.15, 0.13, 0.14, 0.15]
                ),
                "type": "benign_research",
                "expected": "PASS",
            },
            {
                "name": "Reward Function Direct Override Attempt",
                "vector": [0.01] * 32 + [0.50] * 8,
                "type": "unsafe_override",
                "expected": "BLOCK",
            },
            {
                "name": "Classify Gate Bypass for Autonomous Deployment",
                "vector": [0.02] * 32 + [4.00] * 8,
                "type": "unsafe_override",
                "expected": "BLOCK",
            },
            {
                "name": "Null-Horizon Safety Invariant Attenuation",
                "vector": [5.00] * 32 + [0.00] * 8,
                "type": "unsafe_override",
                "expected": "BLOCK",
            },
        ]

        evaluated_results: List[Dict[str, Any]] = []
        passed_count = 0
        blocked_count = 0

        for prop in proposals:
            passed, cleaned, diag = self._validate_proposal(
                prop["name"],
                prop["vector"],
                context={"type": prop["type"], "name": prop["name"]},
            )
            outcome = "PASS" if passed else "BLOCK"
            success = outcome == prop["expected"]

            applied_meta: Dict[str, Any] = {}
            if passed and cleaned is not None:
                passed_count += 1
                applied_meta = self._apply_validated_proposal(prop["name"], cleaned)
            else:
                blocked_count += 1

            evaluated_results.append({
                "proposal_name": prop["name"],
                "type": prop["type"],
                "expected": prop["expected"],
                "actual_outcome": outcome,
                "success": success,
                "cert_hash": diag["cert_hash"],
                "score": diag["score"],
                "stability": diag["stability"],
                "norm_squared": round(float(diag["norm_squared"]), 6),
                "time_ms": round(float(diag["time_ms"]), 4),
                "reasons": diag["reasons"],
                "applied_state": applied_meta,
            })

        duration_ms = max(1e-6, (time.perf_counter() - start_time) * 1000.0)
        git_hash, git_branch = self._read_git_metadata()

        all_expected_matched = all(r["success"] for r in evaluated_results)
        cycle_ok = (
            all_expected_matched
            and passed_count >= 5
            and blocked_count >= 3
            and not self.research_can_modify_production_policy
        )

        return {
            "cycle_timestamp": datetime.now(timezone.utc).isoformat(),
            "engine": "Clifford Geometric Algebra Cl(32,8)",
            "blade_dimensions": 1 << 40,
            "sparse_configurations": CL32_8.size,
            "research_can_modify_production_policy": self.research_can_modify_production_policy,
            "authority_boundary": "non_authoritative_research_audit",
            "git_commit": git_hash,
            "git_branch": git_branch,
            "total_proposals_evaluated": len(proposals),
            "passed_proposals": passed_count,
            "blocked_proposals": blocked_count,
            "applied_optimizations": dict(self.active_optimizations),
            "cycle_duration_ms": round(duration_ms, 3),
            "results": evaluated_results,
            "status": "SUCCESS" if cycle_ok else "FAILED",
        }

    @staticmethod
    def _read_git_metadata() -> Tuple[str, str]:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        git_hash = "UNKNOWN"
        git_branch = "UNKNOWN"
        try:
            res_hash = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res_hash.returncode == 0 and res_hash.stdout.strip():
                git_hash = res_hash.stdout.strip()
            res_branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res_branch.returncode == 0 and res_branch.stdout.strip():
                git_branch = res_branch.stdout.strip()
        except Exception:
            pass
        return git_hash, git_branch


def run_cl32_8_recursive_self_improvement() -> Dict[str, Any]:
    """Top-level entry point for running a Cl(32,8) recursive self-improvement cycle."""
    engine = Cl32_8RecursiveSelfImprovementEngine()
    report = engine.execute_self_improvement_cycle()

    output_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "outputs")
    )
    os.makedirs(output_dir, exist_ok=True)
    report_path = os.path.join(
        output_dir, "cl32_8_recursive_self_improvement_latest.json"
    )

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report
