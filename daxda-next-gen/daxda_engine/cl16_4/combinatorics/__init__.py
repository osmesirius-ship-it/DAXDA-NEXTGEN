# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""Combinatorial framework for Cl(16,4) and high-dimensional Cl(n,k) spaces."""
from typing import Any
from .cl_space import ClSpace
from .state_repr import ClState
from .constraints import ConstraintSystem

_HIGH_DIM_EXPORTS = {
    "SparseClConfig",
    "SparseClSpace",
    "GeneralizedConstraintSystem",
    "CL32_8",
}

__all__ = [
    "ClSpace",
    "ClState",
    "ConstraintSystem",
    "SparseClConfig",
    "SparseClSpace",
    "GeneralizedConstraintSystem",
    "CL32_8",
]


def __getattr__(name: str) -> Any:
    if name in _HIGH_DIM_EXPORTS:
        from . import high_dim_space

        value = getattr(high_dim_space, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals().keys()) | set(__all__))
