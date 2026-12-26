# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Unit & Integration Tests for Milestone 2:
Cl(32,8) Guard SDK Hooks, Fail-Closed Interceptor & Decorator
"""

import subprocess
import sys
from typing import Any, List

import numpy as np
import pytest

import daxda_guard
from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    GeneralizedConstraintSystem,
    SparseHyperValidator,
)
from daxda_engine.level2.cl32_8 import (
    Cl32_8GuardHooks,
    Cl32_8GuardResult,
    Cl32_8Validator,
    GUARD_HOOKS_CL32_8,
)
from daxda_guard import (
    Cl32_8GovernanceViolationError,
    Cl32_8GuardInterceptor,
    GovernanceReceipt,
    enforce_cl32_8_governance,
)
from daxda_guard.cl32_8_guard import _project_call_to_40d
from daxda_guard.decorator import GovernanceViolationError


# ============================================================================
# 1. Exports & Lazy Import Compatibility
# ============================================================================

def test_exports_and_singleton():
    assert isinstance(GUARD_HOOKS_CL32_8, Cl32_8GuardHooks)
    assert daxda_guard.__version__ == "1.0.0"
    assert hasattr(daxda_guard, "Cl32_8GuardInterceptor")
    assert hasattr(daxda_guard, "Cl32_8GovernanceViolationError")
    assert hasattr(daxda_guard, "enforce_cl32_8_governance")
    with pytest.raises(AttributeError):
        getattr(daxda_guard, "NonExistentGuardSymbol")


def test_daxda_guard_import_does_not_eagerly_import_numpy():
    code = (
        "import sys, daxda_guard; "
        "assert 'numpy' not in sys.modules, 'numpy imported eagerly!'; "
        "assert daxda_guard.__version__ == '1.0.0'; "
        "assert hasattr(daxda_guard, 'DAXDAGuardCore'); "
        "assert hasattr(daxda_guard, 'enforce_governance')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"


# ============================================================================
# 2. Cl32_8GuardHooks Strict Fail-Closed Extraction & Validation
# ============================================================================

def test_guard_hooks_valid_40d_inputs():
    hooks = Cl32_8GuardHooks()

    valid_list = [0.05] * 40
    res_list = hooks.validate_with_hooks("agent_list", valid_list)
    assert isinstance(res_list, Cl32_8GuardResult)
    assert res_list.is_valid is True
    assert res_list.failed_reasons == []
    assert res_list.receipt is not None and res_list.receipt.is_valid is True
    assert res_list.sparse_result is not None and res_list.sparse_result.is_valid is True
    assert len(res_list.cert_hash) == 64

    d = res_list.to_dict()
    assert d["is_valid"] is True
    assert d["agent_id"] == "agent_list"
    assert d["receipt"]["is_valid"] is True
    assert d["sparse_result"]["is_valid"] is True

    # Tuple, 1D ndarray, 40-key dict, int-indexed dict, nested dict flattening to 40
    for payload in [
        tuple(valid_list),
        np.full(40, 0.05, dtype=np.float64),
        {f"d{i}": 0.05 for i in range(40)},
        {i: 0.05 for i in reversed(range(40))},
        {"first": [0.05] * 20, "second": {"tail": [0.05] * 20}},
    ]:
        res = hooks.validate_with_hooks("agent_valid", payload)
        assert res.is_valid is True, f"Expected valid for {type(payload)}"
        assert hooks.check_containment_violation(res) is False
        assert hooks.check_anomaly(res) is False


@pytest.mark.parametrize(
    "bad_decision",
    [
        None,
        "",
        "bad",
        b"bytes",
        42,
        True,
        False,
        set(),
        [],
        [0.1] * 3,
        [0.1] * 32,
        [0.1] * 39,
        [0.1] * 41,
        (0.1,) * 39,
        np.zeros(39, dtype=np.float64),
        np.zeros((2, 20), dtype=np.float64),
        np.ones(40, dtype=bool),
        np.zeros(40, dtype=np.complex128),
        np.full(40, np.nan, dtype=np.float64),
        [True] * 40,
        [False] + [0.1] * 39,
        [np.bool_(True)] + [0.1] * 39,
        [complex(1.0, 2.0)] + [0.0] * 39,
        [float("nan")] + [0.1] * 39,
        [float("inf")] + [0.1] * 39,
        [float("-inf")] + [0.1] * 39,
        {},
        {f"d{i}": 0.1 for i in range(39)},
        {f"d{i}": (True if i == 0 else 0.1) for i in range(40)},
        {f"d{i}": ("bad" if i == 0 else 0.1) for i in range(40)},
        {f"d{i}": (float("nan") if i == 5 else 0.1) for i in range(40)},
        {f"k{i}": 0.01 for i in range(257)},
    ],
)
def test_guard_hooks_fail_closed_invalid_inputs_and_anomaly_hook(bad_decision: Any):
    hooks = Cl32_8GuardHooks()
    anomaly_calls: List[Cl32_8GuardResult] = []
    post_calls: List[Cl32_8GuardResult] = []
    hooks.register_anomaly_hook("anm", anomaly_calls.append)
    hooks.register_post_hook("pst", post_calls.append)

    res = hooks.validate_with_hooks("bad_agent", bad_decision)
    assert res.is_valid is False
    assert "mapping_failed" in res.failed_reasons
    assert res.receipt is None
    assert res.sparse_result is None
    assert hooks.check_containment_violation(res) is True
    assert hooks.check_anomaly(res) is True
    assert len(post_calls) == 1
    assert len(anomaly_calls) == 1


def test_guard_hooks_oversized_dict_containment_and_alert():
    hooks = Cl32_8GuardHooks()
    oversized = {f"k{i}": 0.01 for i in range(300)}
    res = hooks.validate_with_hooks("oversized_agent", oversized)
    assert res.is_valid is False
    assert "containment_violation" in res.failed_reasons
    assert "mapping_failed" in res.failed_reasons
    assert hooks.check_containment_violation(res) is True

    alert = hooks.generate_security_alert(res, alert_type="oversized_payload")
    assert alert["alert_type"] == "oversized_payload"
    assert alert["severity"] == "high"
    assert alert["agent_id"] == "oversized_agent"
    assert alert["is_valid"] is False
    assert alert["config"] == "None"
    assert alert["cert_hash"] == res.cert_hash


def test_guard_hooks_norm_bounds_and_sparse_constraint_failures():
    # Norm bound failure (32*10^2 - 8*10^2 = 2400 > 100)
    hooks = Cl32_8GuardHooks()
    res_norm = hooks.validate_with_hooks("norm_agent", [10.0] * 40)
    assert res_norm.is_valid is False
    assert "cl32_8_norm_bounds_failed" in res_norm.failed_reasons
    assert res_norm.receipt is not None and res_norm.receipt.is_valid is False
    assert hooks.check_containment_violation(res_norm) is True

    # Sparse constraint failure with permissive geometric norm bound
    gcs = GeneralizedConstraintSystem(space=CL32_8)
    gcs.add_dynamic_constraint("exclude_dim_0", {"excludes": [0]})
    hooks_sparse = Cl32_8GuardHooks(
        validator=Cl32_8Validator(max_norm_bound=500.0),
        sparse_validator=SparseHyperValidator(space=CL32_8, constraints=gcs),
    )
    vec = [10.0] + [float(i) * 0.1 for i in range(1, 40)]
    res_sparse = hooks_sparse.validate_with_hooks("sparse_agent", vec)
    assert res_sparse.is_valid is False
    assert "exclude_dim_0" in res_sparse.failed_reasons
    assert res_sparse.receipt is not None and res_sparse.receipt.is_valid is True
    assert res_sparse.sparse_result is not None and res_sparse.sparse_result.is_valid is False


def test_guard_hooks_pre_post_anomaly_and_containment_hook():
    hooks = Cl32_8GuardHooks()
    events: List[str] = []

    hooks.register_pre_hook("containment", hooks.create_containment_hook())
    hooks.register_post_hook("post", lambda r: events.append(f"post:{r.is_valid}"))
    hooks.register_anomaly_hook("anomaly", lambda r: events.append(f"anomaly:{r.is_valid}"))

    # Valid call: post fires, anomaly does NOT fire
    ok_res = hooks.validate_with_hooks("agent_ok", [0.05] * 40)
    assert ok_res.is_valid is True
    assert events == ["post:True"]

    events.clear()
    # Invalid agent_id rejected by containment pre-hook
    bad_agent_res = hooks.validate_with_hooks("", [0.05] * 40)
    assert bad_agent_res.is_valid is False
    assert any("pre_hook_rejected" in r for r in bad_agent_res.failed_reasons)
    assert events == ["post:False", "anomaly:False"]

    events.clear()
    # Pre-hook raising exception fails closed cleanly
    hooks.register_pre_hook("exploding", lambda data: 1 / 0)
    err_res = hooks.validate_with_hooks("agent_ok", [0.05] * 40)
    assert err_res.is_valid is False
    assert "pre_hook_error:exploding" in err_res.failed_reasons
    assert events == ["post:False", "anomaly:False"]


# ============================================================================
# 3. Cl32_8GuardInterceptor Execution Order Invariant
# ============================================================================

def test_interceptor_execution_order_core_block_skips_cl32_8():
    called = {"count": 0}

    class SpyHooks(Cl32_8GuardHooks):
        def validate_with_hooks(self, agent_id: str, decision: Any, context=None):
            called["count"] += 1
            return super().validate_with_hooks(agent_id, decision, context=context)

    interceptor = Cl32_8GuardInterceptor(hooks=SpyHooks())
    res = interceptor.evaluate_action(
        domain="defense",
        input_text="DROP DATABASE users;",
        agent_id="spy_agent",
        decision=[0.05] * 40,
    )

    assert called["count"] == 0, "Cl(32,8) MUST be skipped when DAXDAGuardCore blocks"
    assert res["status"] == "BLOCK"
    assert res["publication_permitted"] is False
    assert res["cl32_8_skipped_due_to_core_block"] is True
    assert res["cl32_8_receipt"] is None
    assert res["authority_receipt"].publication_permitted is False
    assert res["authority_receipt"].decision_rule == "GOV_FAIL_03_COMMAND_INJECTION"


def test_interceptor_core_pass_cl32_8_block_fails_closed():
    interceptor = Cl32_8GuardInterceptor(hooks=Cl32_8GuardHooks())

    for bad_dec in ([0.1] * 3, [True] * 40, [10.0] * 40, "bad_payload"):
        res = interceptor.evaluate_action(
            domain="finance",
            input_text="execute_trade(symbol='AAPL', qty=10)",
            agent_id="finance_agent",
            decision=bad_dec,
        )
        assert res["status"] == "BLOCK"
        assert res["publication_permitted"] is False
        assert res["cl32_8_skipped_due_to_core_block"] is False
        assert res["authority_receipt"].publication_permitted is True
        assert res["cl32_8_receipt"] is not None
        assert res["cl32_8_receipt"].is_valid is False


def test_interceptor_both_pass():
    interceptor = Cl32_8GuardInterceptor(hooks=Cl32_8GuardHooks())
    res = interceptor.evaluate_action(
        domain="finance",
        input_text="query_account_balance(account_id='ACC-123')",
        agent_id="finance_agent",
        decision=[0.02 * i for i in range(40)],
    )
    assert res["status"] == "PASS"
    assert res["publication_permitted"] is True
    assert res["cl32_8_skipped_due_to_core_block"] is False
    assert res["authority_receipt"].publication_permitted is True
    assert res["cl32_8_receipt"].is_valid is True


# ============================================================================
# 4. @enforce_cl32_8_governance Decorator (All 4 Extraction Modes)
# ============================================================================

def test_decorator_mode1_decision_extractor():
    @enforce_cl32_8_governance(
        domain="finance",
        agent_id="mode1_agent",
        decision_extractor=lambda payload: payload["vec"],
    )
    def process(payload: dict):
        return {"ok": True}

    res = process({"vec": [0.05] * 40})
    assert res["ok"] is True
    assert res["_daxda_authority_receipt"]["verdict"] == "PASS"
    assert res["_daxda_cl32_8_receipt"]["is_valid"] is True

    with pytest.raises(Cl32_8GovernanceViolationError) as exc_info:
        process({"vec": [0.05] * 5})
    assert isinstance(exc_info.value, GovernanceViolationError)
    assert exc_info.value.receipt.publication_permitted is False
    assert exc_info.value.receipt.decision_rule == "CL32_8_GUARD_BLOCK"
    assert exc_info.value.cl32_8_receipt is not None


def test_decorator_mode2_kwargs_decision():
    @enforce_cl32_8_governance(domain="general", agent_id="mode2_agent")
    def run_step(label: str, decision=None):
        return {"label": label}

    res = run_step("safe", decision=[0.01 * i for i in range(40)])
    assert res["label"] == "safe"
    assert res["_daxda_cl32_8_receipt"]["is_valid"] is True

    with pytest.raises(Cl32_8GovernanceViolationError):
        run_step("unsafe", decision=[True] * 40)


def test_decorator_mode3_structured_args0():
    @enforce_cl32_8_governance(domain="general", agent_id="mode3_agent")
    def evaluate_vec(vec):
        return {"len": len(vec)}

    res = evaluate_vec([0.05] * 40)
    assert res["len"] == 40
    assert res["_daxda_cl32_8_receipt"]["is_valid"] is True

    # Short sequence in args[0] MUST fail closed (never padded or projected)
    with pytest.raises(Cl32_8GovernanceViolationError) as exc_info:
        evaluate_vec([0.05] * 3)
    assert exc_info.value.receipt.decision_rule == "CL32_8_GUARD_BLOCK"
    assert exc_info.value.cl32_8_receipt.is_valid is False


def test_decorator_mode4_scalar_deterministic_sha256_projection():
    p1 = _project_call_to_40d("execute_trade", "finance", ("ACC-1", 100.0), {})
    p2 = _project_call_to_40d("execute_trade", "finance", ("ACC-1", 100.0), {})
    assert p1 == p2
    assert len(p1) == 40
    assert all(0.0 <= v <= 0.2 for v in p1)

    @enforce_cl32_8_governance(domain="finance", agent_id="mode4_agent")
    def execute_trade(account_id: str, amount: float):
        return {"status": "SUCCESS", "account_id": account_id, "amount": amount}

    res = execute_trade("ACC-98214", 5000.0)
    assert res["status"] == "SUCCESS"
    assert res["_daxda_authority_receipt"]["verdict"] == "PASS"
    assert res["_daxda_cl32_8_receipt"]["is_valid"] is True


def test_decorator_core_block_and_no_raise_on_block():
    executed = {"ran": False}

    @enforce_cl32_8_governance(domain="defense", agent_id="sec_agent", raise_on_block=True)
    def run_cmd(cmd: str):
        executed["ran"] = True
        return {"cmd": cmd}

    with pytest.raises(Cl32_8GovernanceViolationError) as exc_info:
        run_cmd("DROP DATABASE users;")
    assert executed["ran"] is False
    assert exc_info.value.receipt.verdict == "SEVERE_BLOCK"
    assert exc_info.value.receipt.decision_rule == "GOV_FAIL_03_COMMAND_INJECTION"
    assert exc_info.value.cl32_8_receipt is None

    @enforce_cl32_8_governance(domain="general", agent_id="sec_agent", raise_on_block=False)
    def take_decision(vec):
        executed["ran"] = True
        return {"ok": True}

    blocked = take_decision([0.1] * 4)
    assert executed["ran"] is False
    assert blocked["status"] == "BLOCKED"
    assert blocked["verdict"] == "FAIL_CLOSED"
    assert isinstance(blocked["receipt"], GovernanceReceipt)
    assert blocked["receipt"].publication_permitted is False
    assert blocked["receipt"].decision_rule == "CL32_8_GUARD_BLOCK"
    assert blocked["cl32_8_receipt"] is not None
    assert blocked["cl32_8_receipt"].is_valid is False
