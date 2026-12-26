<!--
Copyright 2024-2026 Nicole Bess
SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
OR a separately executed formal Commercial License Contract with Nicole Bess.
See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.
-->

# DAXDA Cl(32,8) Hypercombinatorial Governance Engine — User & Operator Manual

This manual explains how to install, embed, serve, and verify the **DAXDA Level 2 `Cl(32,8)` Hypercombinatorial Governance Engine** (`2^40` geometric algebra blades + `C(32,8) = 10,518,300` sparse combinatorial states).

---

## 1. Installation & Environment Setup

Run from the repository root (`DAXDA-NEXTGEN/daxda-next-gen/`):

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt numpy scipy pytest httpx
```

Optional integrations:
- `anthropic` for `daxda_full_query` in `mcp_server.py` (`httpx` is already included above for API/MCP tests and remote `base_url` forwarding in `daxda_cl32_8_run_cycle`)

> **Note on `daxda_guard` minimal installs:** Importing `daxda_guard` alone does **not** eagerly import `numpy`. `Cl32_8GuardInterceptor`, `Cl32_8GovernanceViolationError`, and `enforce_cl32_8_governance` are loaded lazily on first access.

---

## 2. Python SDK Quickstart

### 2.1 40D Geometric Algebra & 32D Sparse Validation
```python
from daxda_engine.level2.cl32_8 import (
    Cl32_8Space,
    Cl32_8Validator,
    Cl32_8EngineIntegration,
    Multivector40,
)
from daxda_engine.cl16_4.combinatorics.high_dim_space import CL32_8, SparseHyperValidator
from daxda_engine.cl16_4.validation.validator import ValidationRequest

# 1. Direct fail-closed 40D validation (requires exact 40 finite non-bool numbers)
validator = Cl32_8Validator()
receipt = validator.validate_vector([0.05] * 40)
assert receipt.is_valid

# 2. Direct 32D sparse combinatorial validation (C(32,8) = 10,518,300 states)
sparse_val = SparseHyperValidator(space=CL32_8)
sparse_res = sparse_val.validate(ValidationRequest(agent_id="agent_1", decision_vector=[0.05] * 32))
assert sparse_res.is_valid

# 3. Unified 40D + 32D engine integration
integration = Cl32_8EngineIntegration()
result = integration.validate_and_integrate(
    agent_id="agent_1",
    decision=[0.05] * 40,
    governance_context={"domain": "finance"},
)
assert result["governance"]["validation_passed"] is True
```

### 2.2 `DAXDAEngineV7` Opt-In Cl(32,8) Manifold Telemetry
`DAXDAEngineV7.evaluate(prompt_text)` preserves exact legacy outputs by default. Pass `include_cl32_8=True` (or call `evaluate_with_cl32_8`) for read-only `Cl(32,8)` telemetry:

```python
from daxda_engine.engine import DAXDAEngineV7

engine = DAXDAEngineV7()
res = engine.evaluate_with_cl32_8("Summarize quarterly audit metrics.")
print(res["verdict"], res["cl32_8_telemetry"]["manifold"], res["cl32_8_telemetry"]["read_only_telemetry"])
```

---

## 3. `daxda_guard` Interceptor & Decorator

### 3.1 `Cl32_8GuardInterceptor` (Dual-Stage Fail-Closed Gate)
`Cl32_8GuardInterceptor` always executes `DAXDAGuardCore` (`Cl(7,0)`) **first**. If `DAXDAGuardCore` blocks the text, `Cl(32,8)` is skipped (`cl32_8_skipped_due_to_core_block=True`). If `DAXDAGuardCore` permits, `Cl32_8GuardHooks` validates the 40D decision fail-closed (rejecting wrong lengths, `bool`, `NaN`, `Inf`, `None`, or constraint violations).

```python
from daxda_guard import Cl32_8GuardInterceptor

interceptor = Cl32_8GuardInterceptor()
res = interceptor.evaluate_action(
    domain="finance",
    input_text="Read portfolio summary for account ACC-100",
    agent_id="portfolio_agent",
    decision=[0.05] * 40,
)
assert res["publication_permitted"] is True
```

### 3.2 `@enforce_cl32_8_governance` Decorator
```python
from daxda_guard import enforce_cl32_8_governance, Cl32_8GovernanceViolationError

@enforce_cl32_8_governance(domain="finance", agent_id="trade_agent", raise_on_block=True)
def submit_allocation(decision):
    return {"allocated": True, "dims": len(decision)}

output = submit_allocation([0.05] * 40)
# Malformed decisions (e.g., [0.05] * 3 or [True] * 40) raise Cl32_8GovernanceViolationError
```

Decision resolution order:
1. `decision_extractor(*args, **kwargs)` if provided
2. `kwargs["decision"]` if present
3. `args[0]` if it is a `list`, `tuple`, `dict`, or `np.ndarray`
4. Deterministic SHA-256 40D projection of `(func.__name__, domain, args, kwargs)` in `[0.0, 0.2]^40`

---

## 4. FastAPI Server (`app.py`)

Start the API server:
```bash
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8080
```

### Endpoints
- `GET /cl32_8/status` — Returns engine status, `blade_manifold_size` (`1099511627776`), `sparse_configurations` (`10518300`), and `authority_boundary`.
- `POST /cl32_8/validate` — Validates a decision payload:
  ```bash
  curl -s -X POST http://localhost:8080/cl32_8/validate \
    -H "Content-Type: application/json" \
    -d '{"agent_id":"api_agent","decision":[0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05,0.05],"domain":"general","input_text":"Safe status check"}'
  ```
  - Include `"input_text"` to run `DAXDAGuardCore` + `Cl32_8GuardHooks` via `Cl32_8GuardInterceptor`.
  - Omit `"input_text"` to run `Cl32_8GuardHooks` directly.
  - Invalid/unsafe payloads fail closed cleanly with `status: "BLOCK"`, `is_valid: false`, `publication_permitted: false`.
- `POST /cl32_8/run-cycle` — Executes `run_cl32_8_recursive_self_improvement()` and writes `outputs/cl32_8_recursive_self_improvement_latest.json`.
- Legacy endpoints `GET /`, `POST /run-cycle`, and `/waveforms/*` remain preserved.

---

## 5. MCP Server (`mcp_server.py`)

Run in stdio mode (zero extra dependencies beyond stdlib for transport; lazy-imports `numpy` modules inside handlers):
```bash
.venv/bin/python mcp_server.py
```
Or SSE mode:
```bash
.venv/bin/python mcp_server.py --port 3010
```

### Cl(32,8) MCP Tools
- **`daxda_cl32_8_validate`**:
  - Arguments: `decision` (required), `agent_id` (default `"mcp_agent"`), `text` (default `""`), `domain` (default `"general"`).
  - Runs `Cl32_8GuardInterceptor.evaluate_action(domain, text, agent_id, decision)`.
- **`daxda_cl32_8_run_cycle`**:
  - Arguments: `base_url` (optional).
  - Posts to `{base_url}/cl32_8/run-cycle` if `base_url` is set and `httpx` is installed; otherwise executes `run_cl32_8_recursive_self_improvement()` locally in-process.
- Legacy tools `daxda_guard_check`, `daxda_run_cycle`, and `daxda_full_query` remain unchanged.

---

## 6. Docker Deployment

Build and run via Docker Compose from `docker/`:
```bash
docker compose -f docker/docker-compose.cl32_8.yml up --build -d
```
Or build directly:
```bash
docker build -f docker/Dockerfile.cl32_8 -t daxda/cl32_8-governance-engine:2.0.0 .
docker run -p 8080:8080 daxda/cl32_8-governance-engine:2.0.0
```
The container image installs `requirements.txt`, `pytest`, `numpy`, `scipy`, and `httpx`, runs `pytest tests/level2/test_cl32_8*.py tests/cl16_4/test_high_dim_space.py -v` and `python tools/level2/benchmark_cl32_8.py --iterations 10000` during build, configures a Python `HEALTHCHECK` verifying both `Cl32_8Validator` (40D) and `SparseHyperValidator(CL32_8)` (32D), and serves `uvicorn app:app` on port `8080`.

---

## 7. Verification Commands

Run all `Cl(32,8)` and `Cl(16,4)` verification suites:
```bash
.venv/bin/pytest tests/level2/ tests/cl16_4/ tests/test_pypi_package_sdk.py tests/test_safety_critical.py tests/test_governed_authority_gate.py -v
```
Run the SI-500 benchmark:
```bash
.venv/bin/python tools/level2/benchmark_cl32_8.py --iterations 10000
```
Run the Recursive Self-Improvement cycle:
```bash
.venv/bin/python tools/run_cl32_8_self_improvement.py
```
