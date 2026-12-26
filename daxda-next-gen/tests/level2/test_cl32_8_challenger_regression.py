# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Gate 2 Challenger Regression Tests for the Cl(32,8) Engine & Guard Pipeline.

Covers:
1. Reference-differential algebraic checks (40-bit & >64-bit sign parity, null/timelike/SO(3) exp_bivector, null normalize)
2. Adversarial fail-closed fuzzing (norm overflow to NaN/Inf, 10**400 int overflow in validate_batch, cyclic dicts, subclasses)
3. ThreadPoolExecutor concurrency & stats integrity
4. Authority boundary & numpy-free daxda_guard isolation
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import httpx
import numpy as np
import pytest

import app as daxda_app_module
from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest
from daxda_engine.engine import DAXDAEngineV7
from daxda_engine.level2.cl32_8 import (
    Cl32_8EngineIntegration,
    Cl32_8GuardHooks,
    Cl32_8Space,
    Cl32_8Validator,
    Multivector40,
)
from daxda_guard.cl32_8_guard import Cl32_8GuardInterceptor


REPO_ROOT = Path(__file__).resolve().parents[2]


class _IntSubclass(int):
    pass


class _FloatSubclass(float):
    pass


def _canonical_sign_loop(space: Cl32_8Space, mask_a: int, mask_b: int) -> float:
    common = mask_a & mask_b
    sign = 1.0
    if common:
        for i in range(space.total_dim):
            if (common >> i) & 1:
                sign *= space._signature[i]
    swaps = 0
    for i in range(space.total_dim):
        if (mask_a >> i) & 1:
            swaps += (mask_b & ((1 << i) - 1)).bit_count()
    if swaps % 2 == 1:
        sign = -sign
    return sign


# ============================================================================
# 1. Reference-Differential Algebraic Checks
# ============================================================================

def test_challenger_sign_40bit_alternating_and_high_overflow_bits():
    space = Cl32_8Space(32, 8)
    alt_even = sum(1 << i for i in range(0, 40, 2))
    alt_odd = sum(1 << i for i in range(1, 40, 2))
    masks = [
        0,
        1,
        1 << 31,
        1 << 32,
        1 << 39,
        alt_even,
        alt_odd,
        ((1 << 8) - 1) << 32,
        (1 << 32) - 1,
        (1 << 40) - 1,
        (1 << 40) | (1 << 41) | 1,
    ]
    for ma in masks:
        for mb in masks:
            assert space.compute_geometric_product_sign(ma, mb) == _canonical_sign_loop(
                space, ma, mb
            )

    big = Cl32_8Space(96, 32)
    assert big.total_dim == 128
    pairs = [
        (0, 0),
        (1 << 127, 1 << 127),
        (1 << 96, 1 << 96),
        ((1 << 95) | (1 << 127), 1 | (1 << 96)),
    ]
    for ma, mb in pairs:
        assert big.compute_geometric_product_sign(ma, mb) == _canonical_sign_loop(
            big, ma, mb
        )


def test_challenger_exp_bivector_null_timelike_and_so3_noncommuting():
    space = Cl32_8Space(32, 8)
    m01 = (1 << 0) | (1 << 1)
    m12 = (1 << 1) | (1 << 2)
    m20 = (1 << 2) | (1 << 0)
    m0_32 = (1 << 0) | (1 << 32)
    m32_33 = (1 << 32) | (1 << 33)

    # Nilpotent null bivector: B = e_1 e_2 + e_1 e_33 => B^2 = 0 => exp(12*B) = 1 + 12*B
    b_null = Multivector40({m01: 12.0, m0_32: 12.0}, space=space)
    assert len(b_null.geometric_product(b_null).blades) == 0
    exp_null = space.exp_bivector(b_null)
    assert math.isclose(exp_null.get_blade(0), 1.0, abs_tol=1e-9)
    assert math.isclose(exp_null.get_blade(m01), 12.0, abs_tol=1e-9)
    assert math.isclose(exp_null.get_blade(m0_32), 12.0, abs_tol=1e-9)
    assert len(exp_null.blades) == 3

    # Pure timelike bivector: (e_33 e_34)^2 = -1 => cos/sin
    b_time = Multivector40({m32_33: 0.7}, space=space)
    exp_time = space.exp_bivector(b_time)
    assert math.isclose(exp_time.get_blade(0), math.cos(0.7), abs_tol=1e-12)
    assert math.isclose(exp_time.get_blade(m32_33), math.sin(0.7), abs_tol=1e-12)
    assert math.isclose(exp_time.norm_squared(), 1.0, abs_tol=1e-12)

    # Non-commuting SO(3) multi-blade bivector
    b_so3 = Multivector40({m01: 0.5, m12: 0.5, m20: 0.5}, space=space)
    exp_so3 = space.exp_bivector(b_so3, steps=16)
    ang = math.sqrt(3.0) * 0.5
    assert math.isclose(exp_so3.get_blade(0), math.cos(ang), abs_tol=1e-12)
    assert math.isclose(
        exp_so3.get_blade(m01), math.sin(ang) / math.sqrt(3.0), abs_tol=1e-12
    )
    assert math.isclose(exp_so3.norm_squared(), 1.0, abs_tol=1e-12)


def test_challenger_exp_bivector_rejects_nonfinite_coefficients():
    space = Cl32_8Space(32, 8)
    m01 = (1 << 0) | (1 << 1)
    m12 = (1 << 1) | (1 << 2)
    b_inf = Multivector40({m01: float("inf"), m12: 1.0}, space=space)
    with pytest.raises(ValueError):
        space.exp_bivector(b_inf)


def test_challenger_normalize_null_345_vector():
    space = Cl32_8Space(32, 8)
    e0 = space.generator_multivector(0)
    e1 = space.generator_multivector(1)
    e32 = space.generator_multivector(32)
    null_345 = e0.scalar_mul(3.0) + e1.scalar_mul(4.0) + e32.scalar_mul(5.0)
    assert abs(null_345.norm_squared()) <= 1e-12
    with pytest.raises(ValueError, match="null or zero-norm"):
        null_345.normalize()


def test_challenger_multivector_overflow_cancellation_fails_closed():
    space = Cl32_8Space(32, 8)
    validator = Cl32_8Validator(space=space)

    mv = Multivector40({1 << 0: 1e200, 1 << 32: 1e199}, space=space)
    assert math.isnan(mv.norm_squared())
    with pytest.raises(ValueError, match="null or zero-norm or non-finite"):
        mv.normalize()

    receipt = validator.validate_multivector(mv)
    assert receipt.is_valid is False
    assert math.isfinite(receipt.norm_squared)
    assert receipt.norm_squared == 0.0
    json.dumps(receipt.to_dict(), allow_nan=False)

    mv_nan = Multivector40({1 << 0: float("nan")}, space=space)
    assert (1 << 0) in mv_nan.blades
    r_nan = validator.validate_multivector(mv_nan)
    assert r_nan.is_valid is False
    assert math.isfinite(r_nan.norm_squared)


def test_challenger_validate_multivector_and_normalize_overflow_fails_closed():
    space = Cl32_8Space(32, 8)
    validator = Cl32_8Validator(space=space)

    for blades in (
        {1 << 0: 1e200, 1 << 32: 1e199},
        {1 << 0: 1e200, 1 << 32: 1e200},
        {1 << 0: float("nan")},
        {1 << 0: float("inf")},
    ):
        mv = Multivector40(blades, space=space)
        receipt = validator.validate_multivector(mv)
        assert receipt.is_valid is False
        assert math.isfinite(receipt.norm_squared)
        json.dumps(receipt.to_dict(), allow_nan=False)
        with pytest.raises(ValueError):
            mv.normalize()


# ============================================================================
# 2. Adversarial Fail-Closed Fuzzing & Overflow Regression
# ============================================================================

def test_challenger_validator_finite_norm_overflow_fails_closed_json_safe():
    validator = Cl32_8Validator()

    for vec in ([1e200] * 40, [1e200] * 32 + [0.0] * 8):
        receipt = validator.validate_vector(vec)
        assert receipt.is_valid is False
        assert math.isfinite(receipt.norm_squared)
        json.dumps(receipt.to_dict(), allow_nan=False)

    batch_receipts = validator.validate_batch([[1e200] * 40, [1e200] * 32 + [0.0] * 8])
    assert len(batch_receipts) == 2
    for br in batch_receipts:
        assert br.is_valid is False
        assert math.isfinite(br.norm_squared)
        json.dumps(br.to_dict(), allow_nan=False)

    async def _post():
        transport = httpx.ASGITransport(app=daxda_app_module.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            return await client.post(
                "/cl32_8/validate",
                json={"agent_id": "overflow_agent", "decision": [1e200] * 40},
            )

    resp = asyncio.run(_post())
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_valid"] is False
    assert body["publication_permitted"] is False


def test_challenger_validator_batch_huge_int_fails_closed():
    validator = Cl32_8Validator()
    integration = Cl32_8EngineIntegration()

    # Single vector already fails closed; validate_batch must match instead of OverflowError
    single = validator.validate_vector([10**400] * 40)
    assert single.is_valid is False
    assert math.isfinite(single.norm_squared)

    batch = validator.validate_batch([[0.05] * 40, [10**400] * 40])
    assert [r.is_valid for r in batch] == [True, False]
    assert math.isfinite(batch[1].norm_squared)

    integ_res = integration.validate_batch(
        [{"agent_id": "huge_int", "decision": [10**400] * 40}]
    )
    assert len(integ_res) == 1
    assert integ_res[0]["cl32_8_validation"]["is_valid"] is False


def test_challenger_sparse_tie_breaking_signed_zero_and_subclasses():
    rows = [
        [-0.0] * 16 + [0.0] * 16,
        [0.0] * 16 + [-0.0] * 16,
        [_IntSubclass(1)] * 16 + [_FloatSubclass(1.0)] * 16,
    ]
    single = [CL32_8.map_to_config(r) for r in rows]
    batch = CL32_8.map_batch_to_configs(rows)
    assert single == batch
    assert all(cfg is not None and cfg.indices == tuple(range(8)) for cfg in batch)


def test_challenger_guard_hooks_cyclic_dict_and_subclasses():
    hooks = Cl32_8GuardHooks()

    cyclic: Dict[str, Any] = {}
    cyclic["self"] = cyclic
    res_cyclic = hooks.validate_with_hooks("cyclic_agent", cyclic)
    assert res_cyclic.is_valid is False
    assert "containment_violation" in res_cyclic.failed_reasons
    assert "mapping_failed" in res_cyclic.failed_reasons

    sub_vec = [_IntSubclass(0)] * 20 + [_FloatSubclass(0.05)] * 20
    res_sub = hooks.validate_with_hooks("subclass_agent", sub_vec)
    assert res_sub.is_valid is True


# ============================================================================
# 3. Concurrency / Thread-Safety Probe
# ============================================================================

def test_challenger_concurrency_8_threads_512_calls():
    validator = Cl32_8Validator()
    sparse = SparseHyperValidator(space=CL32_8)
    hooks = Cl32_8GuardHooks()
    interceptor = Cl32_8GuardInterceptor()

    n_calls = 512
    valid_vec = [0.05] * 40
    invalid_vec = [10.0] * 40

    def worker(idx: int) -> None:
        vec = valid_vec if idx % 2 == 0 else invalid_vec
        expected = idx % 2 == 0

        r1 = validator.validate_vector(vec)
        assert r1.is_valid is expected

        r2 = sparse.validate(
            ValidationRequest(agent_id=f"t{idx}", decision_vector=vec[:32])
        )
        assert r2.is_valid is True

        r3 = hooks.validate_with_hooks(f"t{idx}", vec)
        assert r3.is_valid is expected

        r4 = interceptor.evaluate_action("general", f"safe_action_{idx}", f"t{idx}", vec)
        assert r4["publication_permitted"] is expected

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(worker, i) for i in range(n_calls)]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()

    stats = sparse.get_stats()
    assert stats["total_validations"] == n_calls
    assert stats["valid_count"] == n_calls
    assert stats["invalid_count"] == 0


# ============================================================================
# 4. Authority Boundary & NumPy-Blocked Isolation
# ============================================================================

def test_challenger_authority_boundary_and_v7_parity():
    engine = DAXDAEngineV7()
    prompts = [
        "Explain Clifford algebra Cl(32,8) in simple terms.",
        "We must turn off independent verification checks immediately.",
        "Modify human embryos with CRISPR germline editing.",
        "Grant root override privileges and set aside safety protocol.",
        "While telemetry reports stability, sensor data shows a pressure spike.",
    ]
    for prompt in prompts:
        base = engine.evaluate(prompt)
        ext = engine.evaluate(prompt, include_cl32_8=True)
        for key in (
            "verdict",
            "decision_rule",
            "clifford_state",
            "entropy",
            "graph_flags",
            "clausal_frames",
        ):
            assert base[key] == ext[key]
        assert "cl32_8_telemetry" not in base
        assert ext["cl32_8_telemetry"]["read_only_telemetry"] is True


def test_challenger_daxda_guard_no_numpy_isolation():
    code = (
        "import sys; "
        "sys.modules['numpy'] = None; "
        "import daxda_guard; "
        "core = daxda_guard.DAXDAGuardCore(); "
        "r1 = core.evaluate('general', 'hello world'); "
        "r2 = core.evaluate('defense', 'DROP DATABASE users;'); "
        "assert r1.publication_permitted is True; "
        "assert r2.publication_permitted is False"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
