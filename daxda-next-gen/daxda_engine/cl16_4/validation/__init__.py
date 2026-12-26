# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""Validation pipeline for Cl(16,4) and recursive expansion Cl(n,k) governance engine."""
from typing import Any
from .validator import HyperValidator
from .parallel import ParallelValidator
from .adaptive import AdaptiveConstraintManager
from .online_learner import (
    OnlineConstraintLearner,
    OnlineAdaptiveController,
    ValidationFeedback,
)
from .quantum_validator import (
    QuantumHyperValidator,
    GroverCombinatorialSearch,
    QAOAConstraintSolver,
)

_LAZY_EXPORTS = {
    "SparseHyperValidator": ("..combinatorics.high_dim_space", "SparseHyperValidator"),
    "DistributedClCluster": (".distributed", "DistributedClCluster"),
    "ClSpacePartitioner": (".distributed", "ClSpacePartitioner"),
}

__all__ = [
    "HyperValidator",
    "ParallelValidator",
    "AdaptiveConstraintManager",
    "SparseHyperValidator",
    "OnlineConstraintLearner",
    "OnlineAdaptiveController",
    "ValidationFeedback",
    "QuantumHyperValidator",
    "GroverCombinatorialSearch",
    "QAOAConstraintSolver",
    "DistributedClCluster",
    "ClSpacePartitioner",
]


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORTS:
        import importlib

        mod_name, attr_name = _LAZY_EXPORTS[name]
        mod = importlib.import_module(mod_name, package=__name__)
        value = getattr(mod, attr_name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals().keys()) | set(__all__))
