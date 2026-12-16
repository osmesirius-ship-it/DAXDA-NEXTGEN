# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""DAXDA Guard Python Package - __init__.py
Air-Gapped Synchronous AI Security & Audit SDK.
"""

from .core import DAXDAGuardCore, Multivector, GovernanceReceipt
from .decorator import enforce_governance

__version__ = "1.0.0"
__all__ = ["DAXDAGuardCore", "Multivector", "GovernanceReceipt", "enforce_governance"]
