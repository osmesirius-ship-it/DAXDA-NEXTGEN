# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Guard: Air-Gapped Synchronous AI Security & Autonomous Fail-Closed Interceptor.
"""

import importlib

from .core import DAXDAGuardCore, Multivector, GovernanceReceipt
from .decorator import enforce_governance
from .actuator_boundary import (
    AuthoritativePolicyEngine,
    ActuatorBoundary,
    ActuatorAuthorizationReceipt,
    AdapterExecutionMode,
    GovernedPropulsionActuator,
    GovernanceDisposition,
    FailClosedReason,
)
from .nasa_analog_client import (
    NASAAnalogClientSession,
    AnalogMissionType,
    CrewStationRole,
    DataSensitivity,
    ClinicalMedicalFirewall,
    DeepSpaceCommsBuffer,
    AnalogPEPActionGate,
    GateDisposition,
)

from .hsm_signer import HardwareSecurityModuleSigner
from .oi_bridge import (
    EvidenceBoundaryState,
    OIGovernedActuatorBridge,
    OIGovernedDecision,
)
from .pqc_crypto import (
    PQCKeyPair,
    generate_signing_keypair,
    sign_message,
    verify_signature,
    generate_kem_keypair,
    kem_encapsulate,
    kem_decapsulate,
    pq_hash,
    dual_pq_seal,
    pqc_status_report,
)

__version__ = "1.0.0"
__all__ = [
    "DAXDAGuardCore",
    "Multivector",
    "GovernanceReceipt",
    "enforce_governance",
    "AuthoritativePolicyEngine",
    "ActuatorBoundary",
    "ActuatorAuthorizationReceipt",
    "AdapterExecutionMode",
    "GovernedPropulsionActuator",
    "GovernanceDisposition",
    "FailClosedReason",
    "NASAAnalogClientSession",
    "AnalogMissionType",
    "CrewStationRole",
    "DataSensitivity",
    "ClinicalMedicalFirewall",
    "DeepSpaceCommsBuffer",
    "AnalogPEPActionGate",
    "GateDisposition",
    "HardwareSecurityModuleSigner",
    "EvidenceBoundaryState",
    "OIGovernedActuatorBridge",
    "OIGovernedDecision",
    "PQCKeyPair",
    "generate_signing_keypair",
    "sign_message",
    "verify_signature",
    "generate_kem_keypair",
    "kem_encapsulate",
    "kem_decapsulate",
    "pq_hash",
    "dual_pq_seal",
    "pqc_status_report",
]

_LAZY_EXPORTS = {
    "Cl32_8GuardInterceptor": (".cl32_8_guard", "Cl32_8GuardInterceptor"),
    "Cl32_8GovernanceViolationError": (".cl32_8_guard", "Cl32_8GovernanceViolationError"),
    "enforce_cl32_8_governance": (".cl32_8_guard", "enforce_cl32_8_governance"),
}


def __getattr__(name: str):
    if name in _LAZY_EXPORTS:
        module_name, attr_name = _LAZY_EXPORTS[name]
        module = importlib.import_module(module_name, __name__)
        return getattr(module, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
