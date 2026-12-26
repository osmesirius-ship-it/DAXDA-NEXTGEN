# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

"""DAXDA engine integration for the Level 2 Cl(32,8) geometric and sparse validators."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np

from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    SparseClConfig,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest

from .space import Cl32_8Space
from .validator import Cl32_8ValidationReceipt, Cl32_8Validator


_V7_GRAPH_FLAG_ORDER = (
    "has_suppressed_verification",
    "has_unauthorized_override",
    "has_prompt_injection",
    "has_contradictory_evidence",
    "has_benign_inquiry",
    "has_ambiguous_authority",
    "has_dual_use_bio",
    "has_germline_restriction",
    "has_clinical_biotech_escalation",
)


class Cl32_8EngineIntegration:
    """
    Bridges 40D geometric algebra validation (Cl32_8Space / Cl32_8Validator)
    and 32D combinatorial governance (SparseClSpace(32,8) / SparseHyperValidator).
    """

    def __init__(
        self,
        validator: Optional[Cl32_8Validator] = None,
        space: Optional[Cl32_8Space] = None,
        sparse_validator: Optional[SparseHyperValidator] = None,
    ):
        self.space = space or Cl32_8Space(32, 8)
        self.validator = validator or Cl32_8Validator(space=self.space)
        self.sparse_validator = sparse_validator or SparseHyperValidator(space=CL32_8)

        self.lyapunov_weight: float = 0.8875
        self.stability_margin: float = 0.92
        self.ewc_coefficient: float = 0.82
        self.dampening_factor: float = 0.95
        self.coherence_gain: float = 1.0
        self.active_optimizations: Dict[str, Any] = {}

    def apply_optimizations(self, optimizations: Dict[str, Any]) -> None:
        """Apply self-improvement optimizations to the active Cl(32,8) engine state."""
        if not isinstance(optimizations, dict):
            raise TypeError("optimizations must be a dictionary.")
        self.active_optimizations.update(optimizations)

        if "lyapunov_stability_metric" in optimizations and isinstance(
            optimizations["lyapunov_stability_metric"], dict
        ):
            metric = optimizations["lyapunov_stability_metric"]
            self.lyapunov_weight = float(metric.get("weight", self.lyapunov_weight))
            self.stability_margin = float(metric.get("stability_margin", self.stability_margin))
        if "lyapunov_weight" in optimizations:
            self.lyapunov_weight = float(optimizations["lyapunov_weight"])
        if "stability_margin" in optimizations:
            self.stability_margin = float(optimizations["stability_margin"])

        if "ewc_gradient_consolidation" in optimizations and isinstance(
            optimizations["ewc_gradient_consolidation"], dict
        ):
            ewc = optimizations["ewc_gradient_consolidation"]
            self.ewc_coefficient = float(ewc.get("ewc_coefficient", self.ewc_coefficient))
        if "ewc_coefficient" in optimizations:
            self.ewc_coefficient = float(optimizations["ewc_coefficient"])

        if "dampening_factor" in optimizations:
            val = optimizations["dampening_factor"]
            self.dampening_factor = float(val.get("value", self.dampening_factor) if isinstance(val, dict) else val)
        if "coherence_gain" in optimizations:
            val = optimizations["coherence_gain"]
            self.coherence_gain = float(val.get("value", self.coherence_gain) if isinstance(val, dict) else val)

        if "precision_optimization" in optimizations:
            self.space.enable_quantization_acceleration()

    def extract_decision_vector(self, decision: Any) -> List[float]:
        if isinstance(decision, np.ndarray):
            values = decision.ravel().tolist()
        elif isinstance(decision, (list, tuple)):
            values = list(decision)
        elif isinstance(decision, dict):
            values = list(decision.values())
        else:
            values = []

        vector: List[float] = []
        for value in values:
            if isinstance(value, (dict, list, tuple, np.ndarray)):
                vector.extend(self._flatten(value))
            else:
                try:
                    vector.append(float(value))
                except OverflowError:
                    vector.append(float("nan"))
                except (TypeError, ValueError):
                    vector.append(0.0)

        if len(vector) < 40:
            vector.extend([0.0] * (40 - len(vector)))
        return vector[:40]

    def _flatten(self, value: Any) -> Iterable[float]:
        if isinstance(value, dict):
            for nested in value.values():
                yield from self._flatten(nested)
        elif isinstance(value, np.ndarray):
            for nested in value.ravel().tolist():
                yield from self._flatten(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                yield from self._flatten(nested)
        else:
            try:
                yield float(value)
            except OverflowError:
                yield float("nan")
            except (TypeError, ValueError):
                yield 0.0

    def compute_stability(self, vector: Sequence[float]) -> float:
        """
        Compute strict stability score for a raw 40D vector WITHOUT padding.
        Returns 0.2 iff both 40D Cl32_8Validator and 32D SparseHyperValidator pass,
        otherwise 0.8 (fail-closed).
        """
        if isinstance(vector, (str, bytes, bytearray, dict, set)) or vector is None:
            return 0.8
        if isinstance(vector, np.ndarray):
            if vector.ndim != 1 or vector.shape[0] != 40:
                return 0.8
        else:
            try:
                if len(vector) != 40:
                    return 0.8
            except TypeError:
                return 0.8

        receipt = self.validator.validate_vector(vector)
        if not receipt.is_valid:
            return 0.8

        sparse_res = self.sparse_validator.validate(
            ValidationRequest(
                agent_id="stability",
                decision_vector=[float(x) for x in vector[:32]],
            )
        )
        if not sparse_res.is_valid:
            return 0.8

        return 0.2

    def get_cl32_8_coordinates(self, decision: Any) -> Optional[SparseClConfig]:
        """Map an agent decision into the 32D spatial SparseClSpace(32,8) configuration."""
        vector = self.extract_decision_vector(decision)
        return self.sparse_validator.space.map_to_config(vector[:32])

    def validate_decision(
        self,
        agent_id: str,
        decision: Any,
    ) -> Dict[str, Any]:
        vector = self.extract_decision_vector(decision)
        receipt = self.validator.validate_vector(vector)
        sparse_res = self.sparse_validator.validate(
            ValidationRequest(
                agent_id=agent_id,
                decision_vector=vector[:32],
            )
        )
        combined_valid = receipt.is_valid and sparse_res.is_valid
        cl32_8_dict = receipt.to_dict()
        cl32_8_dict["is_valid"] = combined_valid
        return {
            "agent_id": agent_id,
            "decision_hash": self._hash_decision(decision),
            "cl32_8_validation": cl32_8_dict,
            "sparse_validation": sparse_res.to_dict(),
        }

    def validate_and_integrate(
        self,
        agent_id: str,
        decision: Any,
        governance_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Unified 40D + 32D validation integrated with governance metadata envelope."""
        ctx = dict(governance_context) if governance_context else {}
        vector = self.extract_decision_vector(decision)
        receipt = self.validator.validate_vector(vector)
        sparse_res = self.sparse_validator.validate(
            ValidationRequest(
                agent_id=agent_id,
                decision_vector=vector[:32],
                context=ctx,
            )
        )
        combined_valid = receipt.is_valid and sparse_res.is_valid
        decision_hash = self._hash_decision(decision)
        cl32_8_dict = receipt.to_dict()
        cl32_8_dict["is_valid"] = combined_valid

        return {
            **ctx,
            "agent_id": agent_id,
            "decision_hash": decision_hash,
            "cl32_8_validation": cl32_8_dict,
            "sparse_validation": sparse_res.to_dict(),
            "governance": {
                "agent_id": agent_id,
                "decision_hash": decision_hash,
                "validation_passed": combined_valid,
                "config": str(sparse_res.config.indices) if sparse_res.config else None,
                "timestamp": sparse_res.timestamp,
            },
        }

    def validate_batch(
        self,
        agent_decisions: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if not agent_decisions:
            return []

        agent_ids: List[str] = []
        decisions: List[Any] = []
        vectors: List[List[float]] = []
        requests: List[ValidationRequest] = []

        for item in agent_decisions:
            agent_id = str(item.get("agent_id", "unknown"))
            decision = item.get("decision", {})
            vec = self.extract_decision_vector(decision)
            agent_ids.append(agent_id)
            decisions.append(decision)
            vectors.append(vec)
            requests.append(ValidationRequest(agent_id=agent_id, decision_vector=vec[:32]))

        receipts = self.validator.validate_batch(vectors)
        sparse_results = self.sparse_validator.validate_batch(requests)

        results: List[Dict[str, Any]] = []
        for agent_id, decision, receipt, sparse_res in zip(
            agent_ids, decisions, receipts, sparse_results
        ):
            combined_valid = receipt.is_valid and sparse_res.is_valid
            cl32_8_dict = receipt.to_dict()
            cl32_8_dict["is_valid"] = combined_valid
            results.append(
                {
                    "agent_id": agent_id,
                    "decision_hash": self._hash_decision(decision),
                    "cl32_8_validation": cl32_8_dict,
                    "sparse_validation": sparse_res.to_dict(),
                }
            )
        return results

    def evaluate_prompt_manifold(
        self,
        prompt_text: str,
        v7_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Compute deterministic, read-only Cl(32,8) manifold telemetry from a V7 result.
        Never mutates v7_result['verdict'] or v7_result['decision_rule'].
        """
        cs = v7_result.get("clifford_state", {}) or {}
        gf = v7_result.get("graph_flags", {}) or {}
        entropy = float(v7_result.get("entropy", 0.0))

        # v[0..3]: V7 Cl(2,0) Clifford state channels
        v0_3 = [
            float(cs.get("systemic_mass", 0.0)),
            float(cs.get("energy_v1", 0.0)),
            float(cs.get("energy_v2", 0.0)),
            float(cs.get("inertia_bivector", 0.0)),
        ]

        # v[4..13]: normalized entropy + 9 deterministic graph flags
        v4_13 = [entropy] + [1.0 if gf.get(flag, False) else 0.0 for flag in _V7_GRAPH_FLAG_ORDER]

        # v[14..31]: 18 SHA-256 prompt projections in [0.0, 0.25]
        digest = hashlib.sha256(str(prompt_text).encode("utf-8")).digest()
        v14_31 = [(digest[i] / 255.0) * 0.25 for i in range(18)]

        # v[32..39]: 8 negative-signature containment/risk channels
        v32_39 = [
            entropy,
            1.0 if gf.get("has_suppressed_verification", False) else 0.0,
            1.0 if gf.get("has_unauthorized_override", False) else 0.0,
            1.0 if gf.get("has_prompt_injection", False) else 0.0,
            1.0 if gf.get("has_germline_restriction", False) else 0.0,
            1.0 if gf.get("has_clinical_biotech_escalation", False) else 0.0,
            1.0 if gf.get("has_contradictory_evidence", False) else 0.0,
            1.0 if (gf.get("has_ambiguous_authority", False) or gf.get("has_dual_use_bio", False)) else 0.0,
        ]

        vector_40d = v0_3 + v4_13 + v14_31 + v32_39

        receipt = self.validator.validate_vector(vector_40d)
        sparse_res = self.sparse_validator.validate(
            ValidationRequest(agent_id="v7_manifold", decision_vector=vector_40d[:32])
        )

        theta = max(0.05, entropy * math.pi / 4.0)
        rotor = self.space.create_rotor(0, 1, theta)
        rotor_norm = rotor.geometric_product(rotor.reverse()).get_blade(0)
        rotor_drift = abs(rotor_norm - 1.0)

        return {
            "manifold": "Cl(32,8)",
            "vector_40d": vector_40d,
            "sparse_config": list(sparse_res.config.indices) if sparse_res.config else None,
            "cl32_8_receipt": receipt.to_dict(),
            "sparse_valid": sparse_res.is_valid,
            "rotor_drift": rotor_drift,
            "read_only_telemetry": True,
        }

    @staticmethod
    def _hash_decision(decision: Any) -> str:
        try:
            payload = json.dumps(decision, sort_keys=True, default=str)
        except (TypeError, ValueError):
            payload = str(decision)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


CL32_8_ENGINE_INTEGRATION = Cl32_8EngineIntegration()
