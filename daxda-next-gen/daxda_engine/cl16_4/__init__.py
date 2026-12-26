# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Cl(16,4) Hypercombinatorial Governance Engine
====================================================

A 16-dimensional hypervolume validation space with 4-dimensional constraint satisfaction
for AGI containment and governance.

Cl(16,4) represents the combinatorial configuration space C(16,4) = 16! / (4! * 12!) = 1820
which provides the mathematical foundation for DAXDA's next-generation validation.
"""

from .combinatorics.cl_space import ClSpace
from .validation.validator import HyperValidator
from .validation.parallel import ParallelValidator
from .validation.adaptive import AdaptiveConstraintManager
from .combinatorics.high_dim_space import (
    SparseClSpace,
    SparseClConfig,
    GeneralizedConstraintSystem,
    SparseHyperValidator,
    CL32_8,
)
from .validation.online_learner import (
    OnlineConstraintLearner,
    OnlineAdaptiveController,
    ValidationFeedback,
)
from .validation.quantum_validator import (
    QuantumHyperValidator,
    GroverCombinatorialSearch,
    QAOAConstraintSolver,
)
from .validation.distributed import DistributedClCluster, ClSpacePartitioner
from .verification import (
    CombinatorialPropertyVerifier,
    ConstraintConsistencyProver,
    FormalVerificationReport,
    Lean4Runner,
)
from .recursive_self_improvement import run_recursive_self_improvement, RecursiveSelfImprovementEngine
from .cirl_empowerment import (
    CIRLBeliefPosterior,
    CIRLCl16_4EvaluationResult,
    CandidateActionModel,
    ConstrainedCIRLEmpowermentEngine,
    HumanUtilityParameter,
    build_human_channel_kernel,
    compute_empowerment_blahut_arimoto,
    compute_kl_impact_penalty,
    get_cl16_4_blade_accounting,
    infer_action_model_from_description,
)

__version__ = "1.1.0"
__all__ = [
    "ClSpace",
    "SparseClSpace",
    "SparseClConfig",
    "GeneralizedConstraintSystem",
    "SparseHyperValidator",
    "CL32_8",
    "HyperValidator",
    "ParallelValidator",
    "AdaptiveConstraintManager",
    "OnlineConstraintLearner",
    "OnlineAdaptiveController",
    "ValidationFeedback",
    "QuantumHyperValidator",
    "GroverCombinatorialSearch",
    "QAOAConstraintSolver",
    "DistributedClCluster",
    "ClSpacePartitioner",
    "CombinatorialPropertyVerifier",
    "ConstraintConsistencyProver",
    "FormalVerificationReport",
    "Lean4Runner",
    "run_recursive_self_improvement",
    "RecursiveSelfImprovementEngine",
    "CIRLBeliefPosterior",
    "CIRLCl16_4EvaluationResult",
    "CandidateActionModel",
    "ConstrainedCIRLEmpowermentEngine",
    "HumanUtilityParameter",
    "build_human_channel_kernel",
    "compute_empowerment_blahut_arimoto",
    "compute_kl_impact_penalty",
    "get_cl16_4_blade_accounting",
    "infer_action_model_from_description",
]
