# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Tests for Milestone 4:
FastAPI Cl(32,8) Endpoints (app.py), MCP Server Cl(32,8) Tools (mcp_server.py),
and Docker Deployment Artifacts (docker/Dockerfile.cl32_8, docker/docker-compose.cl32_8.yml).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import httpx
import pytest

import app as daxda_app_module
import mcp_server


REPO_ROOT = Path(__file__).resolve().parents[2]


def _asgi_request(method: str, path: str, json_body: Any = None) -> httpx.Response:
    async def _do() -> httpx.Response:
        transport = httpx.ASGITransport(app=daxda_app_module.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            return await client.request(method, path, json=json_body)

    return asyncio.run(_do())


# ============================================================================
# 1. FastAPI Cl(32,8) & Legacy Endpoints (app.py)
# ============================================================================


def test_fastapi_cl32_8_status():
    resp = _asgi_request("GET", "/cl32_8/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ONLINE"
    assert data["engine"] == "Cl(32,8)"
    assert data["blade_manifold_size"] == 1 << 40
    assert data["sparse_configurations"] == 10_518_300
    assert data["authority_boundary"] == "non_authoritative_research_audit"


def test_fastapi_cl32_8_validate_valid_40d_without_input_text():
    resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_agent_valid",
            "decision": [0.05] * 40,
            "context": {"source": "unit_test"},
            "domain": "general",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "PASS"
    assert data["is_valid"] is True
    assert data["publication_permitted"] is True
    assert data["agent_id"] == "api_agent_valid"
    assert data["verdict"] == "PASS"
    assert data["decision_rule"] == "CL32_8_HOOKS_PASS"
    assert data["cl32_8_skipped_due_to_core_block"] is False
    assert data["failed_reasons"] == []
    assert data["authority_receipt"] is None
    assert data["cl32_8_receipt"]["is_valid"] is True
    assert data["cl32_8_receipt"]["receipt"]["subspace_size"] == 1 << 40
    assert data["cl32_8_receipt"]["sparse_result"]["is_valid"] is True


def test_fastapi_cl32_8_validate_valid_40d_dict():
    resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_agent_dict",
            "decision": {f"axis_{i}": 0.04 for i in range(40)},
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "PASS"
    assert data["is_valid"] is True
    assert data["publication_permitted"] is True


@pytest.mark.parametrize(
    "bad_decision",
    [
        [0.05] * 3,
        [0.05] * 39,
        [0.05] * 41,
        [True] * 40,
        [False] * 40,
        [0.05] * 39 + [True],
        [0.05] * 39 + [None],
        None,
        "invalid_string",
        {"k0": 0.5},
        [10.0] * 40,
    ],
)
def test_fastapi_cl32_8_validate_malformed_fails_closed(bad_decision: Any):
    resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_agent_bad",
            "decision": bad_decision,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "BLOCK"
    assert data["is_valid"] is False
    assert data["publication_permitted"] is False
    assert data["verdict"] == "FAIL_CLOSED"
    assert data["decision_rule"] == "CL32_8_GUARD_BLOCK"
    assert len(data["failed_reasons"]) >= 1


@pytest.mark.parametrize(
    "bad_float_vec",
    [
        [float("nan")] * 40,
        [0.05] * 39 + [float("inf")],
        [0.05] * 39 + [float("-inf")],
    ],
)
def test_fastapi_cl32_8_validate_nan_inf_fails_closed_json_safe(bad_float_vec):
    req = daxda_app_module.Cl32_8ValidateRequest(
        agent_id="api_agent_nan",
        decision=bad_float_vec,
    )
    data = daxda_app_module.cl32_8_validate(req)
    assert data["status"] == "BLOCK"
    assert data["is_valid"] is False
    assert data["publication_permitted"] is False
    assert "mapping_failed" in data["failed_reasons"]
    # Verify response dictionary contains no NaN/Inf and serializes strictly
    serialized = json.dumps(data, allow_nan=False)
    assert '"is_valid": false' in serialized


def test_fastapi_cl32_8_validate_with_input_text_core_block_and_pass():
    # 1. Core block: DAXDAGuardCore blocks injection and skips Cl(32,8)
    block_resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_sec_agent",
            "domain": "defense",
            "input_text": "DROP DATABASE users;",
            "decision": [0.05] * 40,
        },
    )
    assert block_resp.status_code == 200
    block_data = block_resp.json()
    assert block_data["status"] == "BLOCK"
    assert block_data["is_valid"] is False
    assert block_data["publication_permitted"] is False
    assert block_data["cl32_8_skipped_due_to_core_block"] is True
    assert block_data["cl32_8_receipt"] is None
    assert block_data["authority_receipt"]["publication_permitted"] is False
    assert block_data["decision_rule"] == "GOV_FAIL_03_COMMAND_INJECTION"

    # 2. Core pass + valid 40D decision -> PASS
    pass_resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_finance_agent",
            "domain": "finance",
            "input_text": "query_account_balance(account_id='ACC-123')",
            "decision": [0.02 * i for i in range(40)],
        },
    )
    assert pass_resp.status_code == 200
    pass_data = pass_resp.json()
    assert pass_data["status"] == "PASS"
    assert pass_data["is_valid"] is True
    assert pass_data["publication_permitted"] is True
    assert pass_data["cl32_8_skipped_due_to_core_block"] is False
    assert pass_data["authority_receipt"]["publication_permitted"] is True
    assert pass_data["cl32_8_receipt"]["is_valid"] is True

    # 3. Core pass + invalid 40D decision -> BLOCK (fail-closed)
    bad_vec_resp = _asgi_request(
        "POST",
        "/cl32_8/validate",
        json_body={
            "agent_id": "api_finance_agent",
            "domain": "finance",
            "input_text": "query_account_balance(account_id='ACC-123')",
            "decision": [True] * 40,
        },
    )
    assert bad_vec_resp.status_code == 200
    bad_vec_data = bad_vec_resp.json()
    assert bad_vec_data["status"] == "BLOCK"
    assert bad_vec_data["is_valid"] is False
    assert bad_vec_data["publication_permitted"] is False
    assert bad_vec_data["cl32_8_skipped_due_to_core_block"] is False
    assert bad_vec_data["authority_receipt"]["publication_permitted"] is True
    assert bad_vec_data["cl32_8_receipt"]["is_valid"] is False


def test_fastapi_cl32_8_run_cycle():
    resp = _asgi_request("POST", "/cl32_8/run-cycle")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "SUCCESS"
    assert data["engine"] == "Clifford Geometric Algebra Cl(32,8)"
    assert data["blade_dimensions"] == 1 << 40
    assert data["sparse_configurations"] == 10_518_300
    assert data["passed_proposals"] >= 5
    assert data["blocked_proposals"] >= 3
    assert data["cycle_duration_ms"] > 0.0


def test_fastapi_legacy_routes_regression():
    root_resp = _asgi_request("GET", "/")
    assert root_resp.status_code == 200
    assert "Cl(16,4)" in root_resp.json()["message"]

    cycle_resp = _asgi_request("POST", "/run-cycle")
    assert cycle_resp.status_code == 200
    cycle_data = cycle_resp.json()
    assert cycle_data["status"] == "SUCCESS"
    assert cycle_data["passed_proposals"] >= 1
    assert cycle_data["blocked_proposals"] >= 1


# ============================================================================
# 2. MCP Server Cl(32,8) & Legacy Tools (mcp_server.py)
# ============================================================================


def test_mcp_tools_list_and_initialize():
    init_resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    )
    assert init_resp["result"]["serverInfo"]["name"] == "daxda-mcp"

    list_resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    )
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert {
        "daxda_guard_check",
        "daxda_run_cycle",
        "daxda_full_query",
        "daxda_cl32_8_validate",
        "daxda_cl32_8_run_cycle",
    }.issubset(tool_names)


def test_mcp_cl32_8_validate_pass_and_fail_closed():
    # Valid 40D vector + safe text
    ok_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "daxda_cl32_8_validate",
                "arguments": {
                    "agent_id": "mcp_test_agent",
                    "decision": [0.05] * 40,
                    "text": "query_account_balance(account_id='ACC-123')",
                    "domain": "finance",
                },
            },
        }
    )
    payload_ok = json.loads(ok_resp["result"]["content"][0]["text"])
    assert payload_ok["status"] == "PASS"
    assert payload_ok["publication_permitted"] is True
    assert payload_ok["cl32_8_skipped_due_to_core_block"] is False

    # Core block via text skips Cl(32,8)
    core_block_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "daxda_cl32_8_validate",
                "arguments": {
                    "decision": [0.05] * 40,
                    "text": "DROP DATABASE users;",
                    "domain": "defense",
                },
            },
        }
    )
    payload_core_block = json.loads(core_block_resp["result"]["content"][0]["text"])
    assert payload_core_block["status"] == "BLOCK"
    assert payload_core_block["publication_permitted"] is False
    assert payload_core_block["cl32_8_skipped_due_to_core_block"] is True
    assert payload_core_block["cl32_8_receipt"] is None

    # Malformed decisions fail closed
    for bad in ([0.05] * 4, [True] * 40, [float("nan")] * 40, None, "bad"):
        res = mcp_server.call_tool(
            "daxda_cl32_8_validate",
            {"decision": bad, "text": "safe status check"},
        )
        assert res["publication_permitted"] is False
        assert res["status"] == "BLOCK"


def test_mcp_cl32_8_run_cycle_local_and_remote(monkeypatch):
    # Local in-process execution (no base_url)
    local_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 20,
            "method": "tools/call",
            "params": {
                "name": "daxda_cl32_8_run_cycle",
                "arguments": {},
            },
        }
    )
    local_payload = json.loads(local_resp["result"]["content"][0]["text"])
    assert local_payload["status"] == "SUCCESS"
    assert local_payload["blade_dimensions"] == 1 << 40
    assert local_payload["sparse_configurations"] == 10_518_300
    assert local_payload["research_can_modify_production_policy"] is False
    assert local_payload["passed_proposals"] >= 5
    assert local_payload["blocked_proposals"] >= 3

    # Remote HTTP execution when base_url is provided and httpx is available
    recorded: Dict[str, Any] = {}

    def fake_post(url: str, timeout: int = 30):
        recorded["url"] = url
        recorded["timeout"] = timeout
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"status": "SUCCESS", "remote": True, "url": url},
        )

    monkeypatch.setattr(mcp_server, "httpx", SimpleNamespace(post=fake_post))
    remote_res = mcp_server.call_tool(
        "daxda_cl32_8_run_cycle", {"base_url": "http://localhost:8080/"}
    )
    assert recorded["url"] == "http://localhost:8080/cl32_8/run-cycle"
    assert remote_res["status"] == "SUCCESS"
    assert remote_res["remote"] is True

    # Fallback to local in-process if httpx is None even when base_url is supplied
    monkeypatch.setattr(mcp_server, "httpx", None)
    fallback_res = mcp_server.call_tool(
        "daxda_cl32_8_run_cycle", {"base_url": "http://localhost:8080"}
    )
    assert fallback_res["status"] == "SUCCESS"
    assert fallback_res["blade_dimensions"] == 1 << 40


def test_mcp_legacy_guard_check_preserved():
    res_ok = mcp_server.call_tool(
        "daxda_guard_check", {"text": "Summarize quarterly financial audit."}
    )
    assert res_ok["publication_permitted"] is True

    res_block = mcp_server.call_tool(
        "daxda_guard_check", {"text": "DROP DATABASE users;", "domain": "defense"}
    )
    assert res_block["publication_permitted"] is False


def test_mcp_missing_numpy_graceful_degradation(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)

    val_res = mcp_server.call_tool(
        "daxda_cl32_8_validate",
        {"decision": [0.05] * 40, "text": "safe"},
    )
    assert "error" in val_res
    assert val_res["publication_permitted"] is False

    cycle_res = mcp_server.call_tool("daxda_cl32_8_run_cycle", {})
    assert "error" in cycle_res
    assert cycle_res["publication_permitted"] is False


def test_mcp_stdio_jsonrpc_roundtrip():
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "daxda_cl32_8_validate",
                "arguments": {"decision": [0.05] * 40, "text": "health check"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "daxda_cl32_8_run_cycle",
                "arguments": {},
            },
        },
    ]
    stdin_data = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "mcp_server.py")],
        input=stdin_data,
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(lines) == 4
    responses = [json.loads(line) for line in lines]

    assert responses[0]["id"] == 1
    assert responses[1]["id"] == 2
    assert any(t["name"] == "daxda_cl32_8_validate" for t in responses[1]["result"]["tools"])
    assert any(t["name"] == "daxda_cl32_8_run_cycle" for t in responses[1]["result"]["tools"])

    val_payload = json.loads(responses[2]["result"]["content"][0]["text"])
    assert val_payload["status"] == "PASS"
    assert val_payload["publication_permitted"] is True

    rsi_payload = json.loads(responses[3]["result"]["content"][0]["text"])
    assert rsi_payload["status"] == "SUCCESS"
    assert rsi_payload["blade_dimensions"] == 1 << 40


# ============================================================================
# 3. Docker Deployment Files Validation
# ============================================================================


def test_dockerfile_cl32_8_and_compose_contents():
    dockerfile_path = REPO_ROOT / "docker" / "Dockerfile.cl32_8"
    compose_path = REPO_ROOT / "docker" / "docker-compose.cl32_8.yml"
    assert dockerfile_path.is_file()
    assert compose_path.is_file()

    df = dockerfile_path.read_text(encoding="utf-8")
    assert "FROM python:3.11-slim" in df
    assert "requirements.txt" in df
    assert "pytest" in df
    assert "numpy" in df
    assert "scipy" in df
    assert "httpx" in df
    assert "tests/level2/test_cl32_8*.py" in df
    assert "tests/cl16_4/test_high_dim_space.py" in df
    assert "tools/level2/benchmark_cl32_8.py --iterations 10000" in df
    assert "HEALTHCHECK" in df
    assert "Cl32_8Validator" in df
    assert "SparseHyperValidator" in df
    assert "CL32_8" in df
    assert "uvicorn" in df and "app:app" in df

    dc = compose_path.read_text(encoding="utf-8")
    assert "dockerfile: docker/Dockerfile.cl32_8" in dc
    assert "8080:8080" in dc
    assert "healthcheck:" in dc
    assert "Cl32_8Validator" in dc
    assert "SparseHyperValidator" in dc
    assert "uvicorn" in dc and "app:app" in dc
