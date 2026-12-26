# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Level 2 - Cl(32,8) Hypercombinatorial Quantum Geometric Engine Package
"""

import importlib

from .quantum_adapter import PauliOperatorString, QuantumCliffordAdapter
from .space import Blade64, Cl32_8Space, Multivector40
from .validator import Cl32_8ValidationReceipt, Cl32_8Validator
from .integration import Cl32_8EngineIntegration, CL32_8_ENGINE_INTEGRATION

__all__ = [
    "Blade64",
    "Cl32_8Space",
    "Cl32_8ValidationReceipt",
    "Cl32_8Validator",
    "Multivector40",
    "PauliOperatorString",
    "QuantumCliffordAdapter",
    "Cl32_8EngineIntegration",
    "CL32_8_ENGINE_INTEGRATION",
]

_LAZY_EXPORTS = {
    "Cl32_8GuardResult": (".guard_hooks", "Cl32_8GuardResult"),
    "Cl32_8GuardHooks": (".guard_hooks", "Cl32_8GuardHooks"),
    "GUARD_HOOKS_CL32_8": (".guard_hooks", "GUARD_HOOKS_CL32_8"),
    "Cl32_8RecursiveSelfImprovementEngine": (".self_improvement", "Cl32_8RecursiveSelfImprovementEngine"),
    "run_cl32_8_recursive_self_improvement": (".self_improvement", "run_cl32_8_recursive_self_improvement"),
    "Cl32_8BenchmarkResult": (".benchmark", "Cl32_8BenchmarkResult"),
    "Cl32_8Benchmark": (".benchmark", "Cl32_8Benchmark"),
    "CL32_8_BENCHMARK": (".benchmark", "CL32_8_BENCHMARK"),
}


def __getattr__(name: str):
    if name in _LAZY_EXPORTS:
        module_name, attr_name = _LAZY_EXPORTS[name]
        module = importlib.import_module(module_name, __name__)
        return getattr(module, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
