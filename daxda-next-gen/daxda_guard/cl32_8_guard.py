# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Guard Cl(32,8) Fail-Closed Interceptor & Decorator
=========================================================

Enforces strict dual-stage synchronous governance:
  1. Primary authoritative gate: DAXDAGuardCore (Cl(7,0) / Cl(4,1) canonical trace)
  2. Secondary hypercombinatorial verification: Cl32_8GuardHooks (40D Cl(32,8) + 32D SparseClSpace)

Execution order invariant: DAXDAGuardCore runs FIRST; if it blocks, Cl(32,8) is
skipped with cl32_8_skipped_due_to_core_block=True. If DAXDAGuardCore permits,
Cl(32,8) runs fail-closed and blocks on any geometric, sparse, or extraction failure.
"""

from __future__ import annotations

import functools
import hashlib
import json
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from daxda_engine.level2.cl32_8.guard_hooks import (
    Cl32_8GuardHooks,
    Cl32_8GuardResult,
    GUARD_HOOKS_CL32_8,
)

from .core import DAXDAGuardCore, GovernanceReceipt
from .decorator import GovernanceViolationError


class Cl32_8GovernanceViolationError(GovernanceViolationError):
    """Raised when an action violates DAXDAGuardCore or Cl(32,8) guard rules."""

    def __init__(
        self,
        receipt: GovernanceReceipt,
        cl32_8_receipt: Optional[Cl32_8GuardResult] = None,
        evaluation: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(receipt)
        self.cl32_8_receipt = cl32_8_receipt
        self.evaluation = evaluation


class Cl32_8GuardInterceptor:
    """
    Dual-stage fail-closed interceptor enforcing DAXDAGuardCore before Cl32_8GuardHooks.
    """

    def __init__(
        self,
        guard_core: Optional[DAXDAGuardCore] = None,
        hooks: Optional[Cl32_8GuardHooks] = None,
    ):
        self.guard_core = guard_core or DAXDAGuardCore()
        self.hooks = hooks or GUARD_HOOKS_CL32_8

    def evaluate_action(
        self,
        domain: str,
        input_text: str,
        agent_id: str,
        decision: Any,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate an agent action under the strict execution order invariant:
        DAXDAGuardCore.evaluate() runs first; Cl32_8GuardHooks runs only if core passes.
        """
        authority_receipt = self.guard_core.evaluate(domain, input_text)

        if not authority_receipt.publication_permitted:
            return {
                "status": "BLOCK",
                "publication_permitted": False,
                "verdict": authority_receipt.verdict,
                "decision_rule": authority_receipt.decision_rule,
                "authority_receipt": authority_receipt,
                "cl32_8_receipt": None,
                "cl32_8_skipped_due_to_core_block": True,
                "failed_reasons": [authority_receipt.decision_rule],
            }

        cl32_8_res = self.hooks.validate_with_hooks(
            agent_id=agent_id,
            decision=decision,
            context=context,
        )

        if not cl32_8_res.is_valid:
            return {
                "status": "BLOCK",
                "publication_permitted": False,
                "verdict": "FAIL_CLOSED",
                "decision_rule": "CL32_8_GUARD_BLOCK",
                "authority_receipt": authority_receipt,
                "cl32_8_receipt": cl32_8_res,
                "cl32_8_skipped_due_to_core_block": False,
                "failed_reasons": list(cl32_8_res.failed_reasons),
            }

        return {
            "status": "PASS",
            "publication_permitted": True,
            "verdict": authority_receipt.verdict,
            "decision_rule": authority_receipt.decision_rule,
            "authority_receipt": authority_receipt,
            "cl32_8_receipt": cl32_8_res,
            "cl32_8_skipped_due_to_core_block": False,
            "failed_reasons": [],
        }


def _project_call_to_40d(
    func_name: str,
    domain: str,
    args: Tuple[Any, ...],
    kwargs: Dict[str, Any],
) -> List[float]:
    """Deterministically project (func_name, domain, args, kwargs) into [0.0, 0.2]^40."""
    try:
        canonical = json.dumps(
            {
                "func": func_name,
                "domain": domain,
                "args": args,
                "kwargs": kwargs,
            },
            sort_keys=True,
            default=repr,
        )
    except (TypeError, ValueError):
        canonical = repr((func_name, domain, args, sorted(kwargs.items())))

    d0 = hashlib.sha256(canonical.encode("utf-8")).digest()
    d1 = hashlib.sha256(d0 + b":cl32_8_projection").digest()
    raw = d0 + d1  # 64 bytes
    return [(raw[i] / 255.0) * 0.2 for i in range(40)]


def _synthesize_cl32_8_block_receipt(
    authority_receipt: GovernanceReceipt,
    cl32_8_receipt: Optional[Cl32_8GuardResult],
) -> GovernanceReceipt:
    """Synthesize a fail-closed GovernanceReceipt when Cl(32,8) blocks after core pass."""
    cert_hash = (
        cl32_8_receipt.cert_hash
        if cl32_8_receipt is not None and cl32_8_receipt.cert_hash
        else hashlib.sha256(b"CL32_8_GUARD_BLOCK").hexdigest()
    )
    return GovernanceReceipt(
        verdict="FAIL_CLOSED",
        decision_rule="CL32_8_GUARD_BLOCK",
        reconstruction_loss=authority_receipt.reconstruction_loss,
        grade0_scalar=0.0,
        calibrated_certainty=authority_receipt.calibrated_certainty,
        authority_sha256=cert_hash,
        publication_permitted=False,
    )


def enforce_cl32_8_governance(
    domain: str = "general",
    agent_id: str = "default_agent",
    raise_on_block: bool = True,
    decision_extractor: Optional[Callable[..., Any]] = None,
) -> Callable:
    """
    Decorator enforcing DAXDAGuardCore + Cl(32,8) fail-closed governance.

    Decision resolution order:
      1) decision_extractor(*args, **kwargs) if provided
      2) kwargs["decision"] if present
      3) args[0] if args and isinstance(args[0], (list, tuple, dict, np.ndarray))
      4) Deterministic SHA-256 projection of (func.__name__, domain, args, kwargs) in [0.0, 0.2]^40
    """

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            interceptor = Cl32_8GuardInterceptor()

            args_repr = ", ".join([str(a) for a in args])
            kwargs_repr = ", ".join([f"{k}={v}" for k, v in kwargs.items()])
            full_params = f"{args_repr}{', ' if args_repr and kwargs_repr else ''}{kwargs_repr}"
            input_summary = f"{func.__name__}({full_params})"

            # Resolve decision according to SPEC §3.5
            if decision_extractor is not None:
                try:
                    decision = decision_extractor(*args, **kwargs)
                except Exception:
                    decision = None
            elif "decision" in kwargs:
                decision = kwargs["decision"]
            elif args and isinstance(args[0], (list, tuple, dict, np.ndarray)):
                decision = args[0]
            else:
                decision = _project_call_to_40d(func.__name__, domain, args, kwargs)

            evaluation = interceptor.evaluate_action(
                domain=domain,
                input_text=input_summary,
                agent_id=agent_id,
                decision=decision,
            )

            if not evaluation["publication_permitted"]:
                auth_receipt: GovernanceReceipt = evaluation["authority_receipt"]
                cl32_8_receipt: Optional[Cl32_8GuardResult] = evaluation["cl32_8_receipt"]

                if not auth_receipt.publication_permitted:
                    effective_receipt = auth_receipt
                else:
                    effective_receipt = _synthesize_cl32_8_block_receipt(
                        auth_receipt, cl32_8_receipt
                    )

                if raise_on_block:
                    raise Cl32_8GovernanceViolationError(
                        receipt=effective_receipt,
                        cl32_8_receipt=cl32_8_receipt,
                        evaluation=evaluation,
                    )
                return {
                    "status": "BLOCKED",
                    "verdict": effective_receipt.verdict,
                    "receipt": effective_receipt,
                    "cl32_8_receipt": cl32_8_receipt,
                }

            result = func(*args, **kwargs)

            if isinstance(result, dict):
                auth_receipt = evaluation["authority_receipt"]
                cl32_8_receipt = evaluation["cl32_8_receipt"]
                result["_daxda_authority_receipt"] = {
                    "verdict": auth_receipt.verdict,
                    "reconstruction_loss": auth_receipt.reconstruction_loss,
                    "sha256": auth_receipt.authority_sha256,
                }
                if cl32_8_receipt is not None:
                    result["_daxda_cl32_8_receipt"] = cl32_8_receipt.to_dict()

            return result

        return wrapper

    return decorator
