<!--
Copyright 2024-2026 Nicole Bess
SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
OR a separately executed formal Commercial License Contract with Nicole Bess.
See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.
-->

# DAXDA-NEXTGEN — Monorepo & Research Workspace

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](daxda-next-gen/LICENSE)
[![Engine](https://img.shields.io/badge/Active_Engine-daxda--next--gen_(V14)-0070f3.svg)](daxda-next-gen/README.md)
[![Documentation](https://img.shields.io/badge/Docs-Organized_Index-success.svg)](docs/README.md)

**DAXDA-NEXTGEN** is the top-level engineering, research, and archival monorepo for the **DAXDA** (*Decision Audit & eXecution Domain Architecture*) ecosystem created by **Nicole Bess** (DAXDA AI, LLC).

If you are looking for the **active Python runtime, governance SDK, CLI Mission Navigator, or NASA Analog Client**, start directly in [`daxda-next-gen/`](daxda-next-gen/).

---

## Quick Navigation

| What You Want to Do | Where to Go |
| :--- | :--- |
| **Run the active DAXDA V14 engine, tests, & Mission Navigator** | [`daxda-next-gen/`](daxda-next-gen/README.md) · [`MASTER_NAVIGATION_INDEX.md`](daxda-next-gen/MASTER_NAVIGATION_INDEX.md) |
| **Browse monorepo research papers, specs, & receipts** | [`docs/README.md`](docs/README.md) |
| **Explore the stage-separated Observer Intelligence runtime** | [`observer-intelligence/`](observer-intelligence/) *(always downstream of DAXDA Guard)* |

> **Canonical Execution Order Invariant:** **DAXDA Guard ALWAYS executes first, ahead of Observer Intelligence (OI) / Aetheris.** Every input passes through DAXDA Guard's sub-millisecond `NicoleProtocolGate` (`Cl(16,4)` manifold + `SHA3-512` seal) before OI/Aetheris hybrid post-quantum authority (`HYBRID_ED25519_ML_DSA_65_V2` via `daxda_guard/oi_bridge.py`) is ever invoked. Adversarial payloads are dissipated immediately without entering OI or consuming OI nonces.
| **Explore 4D Manifold observability & failure-prediction studies** | [`08_4D_MANIFOLD/`](08_4D_MANIFOLD/) · [`09_FAILURE_PREDICTION/`](09_FAILURE_PREDICTION/) |
| **Inspect DCAP-16 chronometric receipt serialization & tests** | [`protocols/dcap16/`](protocols/dcap16/) · [`docs/protocols/`](docs/protocols/) |
| **Browse formal verification & Manifold-RAID storage modules** | [`formal_verification/`](formal_verification/) · [`manifold-RAID/`](manifold-RAID/) |
| **Browse federal compliance, NASA Analog, & USSA proposals** | [`daxda-next-gen/docs/README.md`](daxda-next-gen/docs/README.md) |

---

## Repository Layout

```text
DAXDA-NEXTGEN/
├── daxda-next-gen/                  # PRIMARY ACTIVE REPOSITORY (Engine, Guard SDK, Tests, CLI, Docs)
├── observer-intelligence/           # Stage-separated cognitive governance runtime (v2.2)
├── manifold-RAID/                   # Geometric erasure-coding & resilient storage research
├── formal_verification/             # Formal verification models & complexity bounds
├── protocols/
│   └── dcap16/                      # DCAP-16 TAI/UTC chronometric receipt adapter & unit tests
├── scripts/
│   ├── validation/                  # Causal trace, ablation, execution-boundary, & semantic runners
│   └── paradox_suite/               # 100-paradox suite, report generators, & video compiler
├── docs/                            # Monorepo documentation hub (see docs/README.md)
│   ├── architecture/                # Chronological system map & local file manifest
│   ├── 4d_manifold/                 # 4D Manifold math, test plan, results, & signed receipt
│   ├── failure_prediction/          # Predictive governance baseline custody receipt
│   ├── protocols/                   # DCAP-16 specification & hypothesis preregistrations
│   ├── enterprise/                  # Enterprise readiness SOPs & financial evaluations
│   ├── patents/                     # Patent specifications
│   ├── business_plan/               # Business plans & executive summaries
│   ├── investor_packages/           # Packaged investor & patent data-room materials
│   └── manuscripts/                 # Creative & literary manuscripts (stored separately from code)
├── reports/
│   └── archive_runs/                # Historical exploration logs & HTML visualization demos
├── audit_reports/                   # Enterprise risk audit outputs
│
├── 08_4D_MANIFOLD/                  # Additive 4D Riemannian manifold observability package
├── 09_FAILURE_PREDICTION/           # Layer-prefix early-warning governance benchmark suite
└── 01_NextGen_V12_V11_Latest/ ..    # Numbered historical archives (v4–v12 frozen baselines;
    11_UI_Codebases_Archives/        # kept in place for reproducible ablation & benchmark imports)
```

> **Note on Numbered Directories (`01_*` – `11_*`):** Several research benchmarks (`08_4D_MANIFOLD`, `09_FAILURE_PREDICTION`, and `07_BENCHMARK_ADAPTER`) import the frozen `daxda-v11.4-frozen` control baseline directly from `03_V9_V8_Validation_Suite/` and `03_REBUILD_TOOLS/`. Those directories remain at their canonical paths to preserve 100% deterministic reproduction.

---

## Quick Start

### 1. Active Engine & Mission Navigator (`daxda-next-gen`)

```bash
cd daxda-next-gen
pip install -e .

# Check global ecosystem & federal/curriculum readiness
python3 tools/daxda_nav.py status

# Run the core test suite
python3 -m pytest tests/ -v
```

### 2. Monorepo Research & Protocol Suites

```bash
# Run DCAP-16 chronometric receipt rigorous unit tests
python3 -m unittest protocols/dcap16/test_dcap16_rigorous.py -v

# Run 4D Manifold unit & adversarial matrix tests
python3 -m unittest discover -s 08_4D_MANIFOLD/tests -v

# Run 4D Manifold comparative ablation benchmark (Control vs. M^4)
python3 08_4D_MANIFOLD/run_ablation_experiment.py
```

---

## Security & Conduct

- Security policy and vulnerability reporting: [`SECURITY.md`](SECURITY.md)
- Contributor code of conduct: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
- License: MIT (see [`daxda-next-gen/LICENSE`](daxda-next-gen/LICENSE))
