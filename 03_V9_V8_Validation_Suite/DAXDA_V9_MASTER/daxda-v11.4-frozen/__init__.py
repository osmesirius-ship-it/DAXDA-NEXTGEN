# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""DAXDA Next-Gen Python Package Initialization.

Exposes core Clifford geometric algebra components, cognitive loop solvers,
linguistic blade transfer engines, and governed authority gates.
"""

from cl_n import CliffordAlgebra, Multivector
from universal_encoder import UniversalEncoder
from adaptive_transport import AdaptiveRotorTransport
from cognitive_loop import CognitiveLoop
from linguistic_transfer import LinguisticBladeTransfer
from governed_authority_gate import GovernedAuthorityGate
from formal_scalar_baseline import FormalScalarBaseline
from daxda_engine_nextgen import DAXDAEngineNextGen

__version__ = "12.0.1-GOVERNED"

__all__ = [
    "CliffordAlgebra",
    "Multivector",
    "UniversalEncoder",
    "AdaptiveRotorTransport",
    "CognitiveLoop",
    "LinguisticBladeTransfer",
    "GovernedAuthorityGate",
    "FormalScalarBaseline",
    "DAXDAEngineNextGen",
    "__version__"
]
