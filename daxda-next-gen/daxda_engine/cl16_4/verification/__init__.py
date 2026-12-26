# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Formal Verification Package for DAXDA Cl(n,k) Governance Engine
===============================================================
"""

from .formal_prover import (
    CombinatorialPropertyVerifier,
    ConsistencyCheckResult,
    ConstraintConsistencyProver,
    FormalVerificationReport,
    Lean4Runner,
    LeanVerificationResult,
    TheoremProofRecord,
)

__all__ = [
    "Lean4Runner",
    "LeanVerificationResult",
    "CombinatorialPropertyVerifier",
    "ConstraintConsistencyProver",
    "ConsistencyCheckResult",
    "TheoremProofRecord",
    "FormalVerificationReport",
]
