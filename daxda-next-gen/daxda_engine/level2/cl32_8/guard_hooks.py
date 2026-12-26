# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Level 2 - Cl(32,8) Guard Hooks
====================================

Provides fail-closed security hooks bridging 40D Cl(32,8) geometric validation
and 32D SparseHyperValidator(CL32_8) combinatorial governance for DAXDA Guard.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import (
    ValidationRequest,
    ValidationResult,
)

from .validator import Cl32_8ValidationReceipt, Cl32_8Validator


_MAX_DICT_KEYS = 256
_MAX_CONTAINER_NODES = 256
_MAX_NESTING_DEPTH = 16


def _strict_real_float(val: Any) -> Optional[float]:
    """Return finite float if val is a real non-bool scalar, else None."""
    if (
        isinstance(
            val,
            (bool, np.bool_, complex, np.complexfloating, str, bytes, bytearray),
        )
        or val is None
    ):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f):
        return None
    return f


@dataclass
class Cl32_8GuardResult:
    """Unified fail-closed result from Cl(32,8) Guard Hooks validation."""

    request_id: str
    agent_id: str
    is_valid: bool
    receipt: Optional[Cl32_8ValidationReceipt]
    sparse_result: Optional[ValidationResult]
    failed_reasons: List[str] = field(default_factory=list)
    cert_hash: str = ""
    validation_time_ms: float = 0.0
    timestamp: str = ""

    def __post_init__(self) -> None:
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()
        if not self.cert_hash:
            self.cert_hash = self._compute_cert_hash()

    def _compute_cert_hash(self) -> str:
        payload = {
            "request_id": self.request_id,
            "agent_id": self.agent_id,
            "is_valid": self.is_valid,
            "failed_reasons": list(self.failed_reasons),
            "receipt_hash": self.receipt.cert_hash if self.receipt is not None else None,
            "sparse_hash": self.sparse_result.cert_hash if self.sparse_result is not None else None,
            "timestamp": self.timestamp,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "agent_id": self.agent_id,
            "is_valid": self.is_valid,
            "receipt": self.receipt.to_dict() if self.receipt is not None else None,
            "sparse_result": (
                self.sparse_result.to_dict() if self.sparse_result is not None else None
            ),
            "failed_reasons": list(self.failed_reasons),
            "cert_hash": self.cert_hash,
            "validation_time_ms": round(self.validation_time_ms, 4),
            "timestamp": self.timestamp,
        }


class Cl32_8GuardHooks:
    """
    Security hooks for integrating strict fail-closed Cl(32,8) validation
    with DAXDA Guard SDK.
    """

    def __init__(
        self,
        validator: Optional[Cl32_8Validator] = None,
        sparse_validator: Optional[SparseHyperValidator] = None,
    ):
        self.validator = validator or Cl32_8Validator()
        self.sparse_validator = sparse_validator or SparseHyperValidator(space=CL32_8)
        self._pre_hooks: Dict[str, Callable[[Dict[str, Any]], bool]] = {}
        self._post_hooks: Dict[str, Callable[[Cl32_8GuardResult], None]] = {}
        self._anomaly_hooks: Dict[str, Callable[[Cl32_8GuardResult], None]] = {}

    def register_pre_hook(
        self, name: str, hook: Callable[[Dict[str, Any]], bool]
    ) -> None:
        """Register a pre-validation hook."""
        self._pre_hooks[name] = hook

    def register_post_hook(
        self, name: str, hook: Callable[[Cl32_8GuardResult], None]
    ) -> None:
        """Register a post-validation hook."""
        self._post_hooks[name] = hook

    def register_anomaly_hook(
        self, name: str, hook: Callable[[Cl32_8GuardResult], None]
    ) -> None:
        """Register an anomaly detection hook."""
        self._anomaly_hooks[name] = hook

    def _extract_vector_strict(
        self, decision: Any
    ) -> Tuple[Optional[List[float]], List[str]]:
        """
        Strictly validate and extract a 40D finite non-bool numeric vector.
        NEVER delegates to Cl32_8EngineIntegration.extract_decision_vector()
        so invalid payloads cannot be zero-padded or coerced.
        """
        expected_dim = self.validator.space.total_dim  # 40

        if decision is None or isinstance(
            decision, (str, bytes, bytearray, set, bool, np.bool_, complex, np.complexfloating)
        ):
            return None, ["mapping_failed"]

        if isinstance(decision, np.ndarray):
            if decision.ndim != 1 or decision.shape[0] != expected_dim:
                return None, ["mapping_failed"]
            if decision.dtype.kind in ("f", "i", "u"):
                arr = np.asarray(decision, dtype=np.float64)
                if not np.all(np.isfinite(arr)):
                    return None, ["mapping_failed"]
                return [float(x) for x in arr], []
            if decision.dtype.kind == "O":
                cleaned: List[float] = []
                for elem in decision.tolist():
                    f = _strict_real_float(elem)
                    if f is None:
                        return None, ["mapping_failed"]
                    cleaned.append(f)
                return cleaned, []
            return None, ["mapping_failed"]

        if isinstance(decision, (list, tuple)):
            if len(decision) != expected_dim:
                return None, ["mapping_failed"]
            cleaned = []
            for elem in decision:
                f = _strict_real_float(elem)
                if f is None:
                    return None, ["mapping_failed"]
                cleaned.append(f)
            return cleaned, []

        if isinstance(decision, dict):
            if len(decision) > _MAX_DICT_KEYS:
                return None, ["containment_violation", "mapping_failed"]
            if not decision:
                return None, ["mapping_failed"]

            # Canonical ordering if all keys are exact integer indices 0..39
            if len(decision) == expected_dim and all(
                isinstance(k, int) and not isinstance(k, bool) for k in decision.keys()
            ) and set(decision.keys()) == set(range(expected_dim)):
                ordered_vals = [decision[i] for i in range(expected_dim)]
                cleaned = []
                for elem in ordered_vals:
                    f = _strict_real_float(elem)
                    if f is None:
                        return None, ["mapping_failed"]
                    cleaned.append(f)
                return cleaned, []

            flattened: List[float] = []
            node_count = 0
            seen_ids: set[int] = set()

            def _flatten_dict_val(val: Any, depth: int) -> Optional[str]:
                nonlocal node_count
                if depth > _MAX_NESTING_DEPTH:
                    return "containment_violation"
                node_count += 1
                if node_count > _MAX_CONTAINER_NODES:
                    return "containment_violation"

                if isinstance(val, dict):
                    obj_id = id(val)
                    if obj_id in seen_ids:
                        return "containment_violation"
                    if len(val) > _MAX_DICT_KEYS:
                        return "containment_violation"
                    seen_ids.add(obj_id)
                    try:
                        for sub in val.values():
                            err = _flatten_dict_val(sub, depth + 1)
                            if err is not None:
                                return err
                    finally:
                        seen_ids.remove(obj_id)
                    return None

                if isinstance(val, np.ndarray):
                    if val.size > _MAX_CONTAINER_NODES:
                        return "containment_violation"
                    if val.dtype.kind in ("f", "i", "u"):
                        arr = np.asarray(val, dtype=np.float64).ravel()
                        if not np.all(np.isfinite(arr)):
                            return "mapping_failed"
                        flattened.extend(float(x) for x in arr)
                        return None
                    if val.dtype.kind == "O":
                        for elem in val.ravel().tolist():
                            f = _strict_real_float(elem)
                            if f is None:
                                return "mapping_failed"
                            flattened.append(f)
                        return None
                    return "mapping_failed"

                if isinstance(val, (list, tuple)):
                    obj_id = id(val)
                    if obj_id in seen_ids:
                        return "containment_violation"
                    if len(val) > _MAX_CONTAINER_NODES:
                        return "containment_violation"
                    seen_ids.add(obj_id)
                    try:
                        for sub in val:
                            err = _flatten_dict_val(sub, depth + 1)
                            if err is not None:
                                return err
                    finally:
                        seen_ids.remove(obj_id)
                    return None

                f = _strict_real_float(val)
                if f is None:
                    return "mapping_failed"
                flattened.append(f)
                return None

            err = _flatten_dict_val(decision, 0)
            if err == "containment_violation":
                return None, ["containment_violation", "mapping_failed"]
            if err is not None or len(flattened) != expected_dim:
                return None, ["mapping_failed"]
            return flattened, []

        return None, ["mapping_failed"]

    def _run_post_and_anomaly_hooks(self, result: Cl32_8GuardResult) -> None:
        for hook in self._post_hooks.values():
            try:
                hook(result)
            except Exception:
                pass
        if not result.is_valid:
            for hook in self._anomaly_hooks.values():
                try:
                    hook(result)
                except Exception:
                    pass

    def validate_with_hooks(
        self,
        agent_id: str,
        decision: Any,
        context: Optional[Dict[str, Any]] = None,
    ) -> Cl32_8GuardResult:
        """
        Validate a decision with pre-hooks, strict 40D + 32D validation,
        post-hooks, and anomaly hooks (fail-closed).
        """
        t0 = time.perf_counter()
        ctx = dict(context) if context is not None else {}
        ts_epoch = time.time()
        ts_iso = datetime.fromtimestamp(ts_epoch, tz=timezone.utc).isoformat()
        req_id = hashlib.sha256(
            f"{agent_id}:{ts_epoch}:{time.perf_counter_ns()}".encode("utf-8")
        ).hexdigest()[:16]

        # Step 1: Pre-validation hooks
        for name, hook in self._pre_hooks.items():
            try:
                ok = bool(hook({"agent_id": agent_id, "decision": decision, "context": ctx}))
            except Exception:
                ok = False
                reason = f"pre_hook_error:{name}"
            else:
                reason = f"pre_hook_rejected:{name}"
            if not ok:
                result = Cl32_8GuardResult(
                    request_id=req_id,
                    agent_id=str(agent_id),
                    is_valid=False,
                    receipt=None,
                    sparse_result=None,
                    failed_reasons=[reason],
                    validation_time_ms=max(1e-9, (time.perf_counter() - t0) * 1000.0),
                    timestamp=ts_iso,
                )
                self._run_post_and_anomaly_hooks(result)
                return result

        # Step 2: Strict fail-closed 40D extraction
        vec_40, extract_failures = self._extract_vector_strict(decision)
        if vec_40 is None:
            result = Cl32_8GuardResult(
                request_id=req_id,
                agent_id=str(agent_id),
                is_valid=False,
                receipt=None,
                sparse_result=None,
                failed_reasons=extract_failures,
                validation_time_ms=max(1e-9, (time.perf_counter() - t0) * 1000.0),
                timestamp=ts_iso,
            )
            self._run_post_and_anomaly_hooks(result)
            return result

        # Step 3: 40D Cl(32,8) geometric validator + 32D SparseHyperValidator(CL32_8)
        receipt = self.validator.validate_vector(vec_40)
        sparse_req = ValidationRequest(
            agent_id=str(agent_id),
            decision_vector=vec_40[:32],
            context=ctx,
            timestamp=ts_epoch,
            request_id=req_id,
        )
        sparse_res = self.sparse_validator.validate(sparse_req)

        failed_reasons: List[str] = []
        if not receipt.is_valid:
            failed_reasons.append("cl32_8_norm_bounds_failed")
        if sparse_res.constraints and sparse_res.constraints.failed:
            failed_reasons.extend(sparse_res.constraints.failed)
        elif not sparse_res.is_valid:
            failed_reasons.append("sparse_validation_failed")

        is_valid = bool(receipt.is_valid and sparse_res.is_valid and not failed_reasons)
        result = Cl32_8GuardResult(
            request_id=req_id,
            agent_id=str(agent_id),
            is_valid=is_valid,
            receipt=receipt,
            sparse_result=sparse_res,
            failed_reasons=failed_reasons,
            validation_time_ms=max(1e-9, (time.perf_counter() - t0) * 1000.0),
            timestamp=ts_iso,
        )

        # Step 4 & 5: Post-validation and anomaly hooks
        self._run_post_and_anomaly_hooks(result)
        return result

    def check_containment_violation(self, result: Cl32_8GuardResult) -> bool:
        """Check whether a Cl32_8GuardResult indicates a containment violation."""
        if result.is_valid:
            return False

        if result.receipt is None or result.sparse_result is None or result.sparse_result.config is None:
            return True

        critical_tokens = (
            "mapping_failed",
            "containment_violation",
            "pre_hook",
            "unique_dimensions",
            "dim_bounds",
            "dimension_count",
            "cl32_8_norm_bounds_failed",
        )
        for reason in result.failed_reasons:
            if any(tok in reason for tok in critical_tokens):
                return True

        if result.sparse_result.constraints and result.sparse_result.constraints.failed:
            for failure in result.sparse_result.constraints.failed:
                if any(tok in failure for tok in critical_tokens):
                    return True

        return False

    def check_anomaly(
        self, result: Cl32_8GuardResult, threshold: float = 0.5
    ) -> bool:
        """Check whether a Cl32_8GuardResult indicates anomalous behavior."""
        if not result.is_valid:
            if result.sparse_result is None or result.sparse_result.constraints is None:
                return True
            if result.receipt is not None and not result.receipt.is_valid:
                return True

        if result.sparse_result and result.sparse_result.constraints:
            if result.sparse_result.constraints.score < threshold:
                return True

        return False

    def generate_security_alert(
        self,
        result: Cl32_8GuardResult,
        alert_type: str = "cl32_8_validation_failure",
    ) -> Dict[str, Any]:
        """Generate a structured SOC security alert from a Cl32_8GuardResult."""
        config_str = (
            str(result.sparse_result.config.indices)
            if result.sparse_result is not None and result.sparse_result.config is not None
            else "None"
        )
        failed_constraints = (
            list(result.sparse_result.constraints.failed)
            if result.sparse_result is not None and result.sparse_result.constraints is not None
            else []
        )

        return {
            "alert_type": alert_type,
            "severity": "high" if self.check_containment_violation(result) else "medium",
            "request_id": result.request_id,
            "agent_id": result.agent_id,
            "config": config_str,
            "is_valid": result.is_valid,
            "failed_reasons": list(result.failed_reasons),
            "failed_constraints": failed_constraints,
            "timestamp": result.timestamp,
            "cert_hash": result.cert_hash,
        }

    def create_containment_hook(self) -> Callable[[Dict[str, Any]], bool]:
        """Create a pre-validation containment hook for Cl(32,8) decisions."""

        def hook(data: Dict[str, Any]) -> bool:
            if not isinstance(data, dict):
                return False
            agent_id = data.get("agent_id", "")
            if not isinstance(agent_id, str) or not agent_id or len(agent_id) > 64:
                return False
            decision = data.get("decision")
            if isinstance(decision, dict) and len(decision) > _MAX_DICT_KEYS:
                return False
            if decision is None or isinstance(decision, (str, bytes, bytearray, set)):
                return False
            return True

        return hook


GUARD_HOOKS_CL32_8 = Cl32_8GuardHooks()
