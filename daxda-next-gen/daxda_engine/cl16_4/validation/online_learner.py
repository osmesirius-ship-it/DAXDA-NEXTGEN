# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Real-Time Adaptive Constraint Learning for Cl(n,k) Governance
==============================================================

Provides streaming online logistic/linear threat classification, anti-poisoning
input sanitization, EWMA / Page-Hinkley regime-shift drift detection, automatic
rule synthesis/pruning with feasibility caps and an immutable safety floor,
SHA-256 tamper-evident audit chaining, and integration with
``ConstraintSystem`` / ``GeneralizedConstraintSystem`` and
``AdaptiveConstraintManager``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Sequence, Set, Tuple, Protocol, runtime_checkable

import numpy as np

from .adaptive import AdaptiveConstraintManager, ThreatLevel


IMMUTABLE_SAFETY_FLOOR: frozenset[str] = frozenset({
    "unique_dimensions",
    "dim_bounds",
    "dimension_count",
    "dim_0_bounds",
    "dim_1_bounds",
    "dim_2_bounds",
    "dim_3_bounds",
})


def _is_safety_floor_constraint(name: str) -> bool:
    """Return True if constraint name belongs to the immutable safety floor."""
    if name in IMMUTABLE_SAFETY_FLOOR:
        return True
    if name.startswith("dim_") and name.endswith("_bounds"):
        mid = name[4:-7]
        if mid.isdigit():
            return True
    return False


@runtime_checkable
class ConfigLike(Protocol):
    """Structural protocol satisfied by ClConfig and SparseClConfig."""
    indices: Tuple[int, ...]


@runtime_checkable
class SpaceLike(Protocol):
    """Structural protocol satisfied by ClSpace and SparseClSpace."""
    n: int
    k: int

    def map_to_config(self, coordinates: List[float]) -> Optional[ConfigLike]: ...
    def get_config(self, indices: Tuple[int, ...]) -> Optional[ConfigLike]: ...


@runtime_checkable
class ConstraintSystemLike(Protocol):
    """Structural protocol satisfied by ConstraintSystem and GeneralizedConstraintSystem."""
    constraints: Dict[str, Any]

    def register_constraint(
        self,
        name: str,
        description: str,
        check_func: Any,
        severity: str = "hard",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None: ...

    def remove_constraint(self, name: str) -> bool: ...
    def check_config(self, config: Any) -> Any: ...


@dataclass
class ValidationFeedback:
    """Feedback record from an executed or verified decision."""
    decision_vector: List[float]
    config: Optional[ConfigLike] = None
    is_safe: bool = True
    threat_score: float = 0.0
    agent_id: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class LearnedConstraintRule:
    """A constraint rule synthesized from online validation feedback."""
    name: str
    rule_type: str  # "linear_separator", "dimension_exclusion", "sum_bound"
    params: Dict[str, Any]
    confidence: float
    support_count: int
    active: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "rule_type": self.rule_type,
            "params": self.params,
            "confidence": float(self.confidence),
            "support_count": int(self.support_count),
            "active": bool(self.active),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LearnedConstraintRule":
        return cls(
            name=str(data["name"]),
            rule_type=str(data["rule_type"]),
            params=dict(data["params"]),
            confidence=float(data["confidence"]),
            support_count=int(data["support_count"]),
            active=bool(data["active"]),
        )


@dataclass
class OnlineLearnerConfig:
    """Hyperparameters and bounds for OnlineConstraintLearner."""
    n_dims: int = 16
    k_dims: int = 4
    learning_rate: float = 0.1
    l2_reg: float = 1e-3
    max_weight_norm: float = 10.0
    ewma_alpha: float = 0.05
    drift_z_threshold: float = 3.0
    min_samples_for_rule_synthesis: int = 20
    risk_threshold: float = 0.65
    cooldown_updates: int = 10
    history_maxlen: int = 500

    def __post_init__(self) -> None:
        if isinstance(self.n_dims, bool) or self.n_dims < 2:
            raise ValueError(f"n_dims must be an int >= 2, got {self.n_dims!r}")
        if isinstance(self.k_dims, bool) or not (1 <= self.k_dims < self.n_dims):
            raise ValueError(
                f"k_dims must satisfy 1 <= k_dims < n_dims, got k={self.k_dims!r}, n={self.n_dims!r}"
            )
        for fname in (
            "learning_rate",
            "l2_reg",
            "max_weight_norm",
            "ewma_alpha",
            "drift_z_threshold",
            "risk_threshold",
        ):
            val = getattr(self, fname)
            if isinstance(val, bool) or not math.isfinite(val):
                raise ValueError(f"{fname} must be finite, got {val!r}")
        if self.learning_rate <= 0.0:
            raise ValueError("learning_rate must be > 0")
        if self.l2_reg < 0.0:
            raise ValueError("l2_reg must be >= 0")
        if self.max_weight_norm <= 0.0:
            raise ValueError("max_weight_norm must be > 0")
        if not (0.0 < self.ewma_alpha <= 1.0):
            raise ValueError("ewma_alpha must be in (0, 1]")
        if self.drift_z_threshold <= 0.0:
            raise ValueError("drift_z_threshold must be > 0")
        if not (0.0 < self.risk_threshold < 1.0):
            raise ValueError("risk_threshold must be in (0, 1)")
        if self.min_samples_for_rule_synthesis < 1:
            raise ValueError("min_samples_for_rule_synthesis must be >= 1")
        if self.cooldown_updates < 0:
            raise ValueError("cooldown_updates must be >= 0")
        if self.history_maxlen < 1:
            raise ValueError("history_maxlen must be >= 1")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "n_dims": int(self.n_dims),
            "k_dims": int(self.k_dims),
            "learning_rate": float(self.learning_rate),
            "l2_reg": float(self.l2_reg),
            "max_weight_norm": float(self.max_weight_norm),
            "ewma_alpha": float(self.ewma_alpha),
            "drift_z_threshold": float(self.drift_z_threshold),
            "min_samples_for_rule_synthesis": int(self.min_samples_for_rule_synthesis),
            "risk_threshold": float(self.risk_threshold),
            "cooldown_updates": int(self.cooldown_updates),
            "history_maxlen": int(self.history_maxlen),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OnlineLearnerConfig":
        return cls(
            n_dims=int(data["n_dims"]),
            k_dims=int(data.get("k_dims", max(1, min(4, int(data["n_dims"]) - 1)))),
            learning_rate=float(data["learning_rate"]),
            l2_reg=float(data["l2_reg"]),
            max_weight_norm=float(data["max_weight_norm"]),
            ewma_alpha=float(data["ewma_alpha"]),
            drift_z_threshold=float(data["drift_z_threshold"]),
            min_samples_for_rule_synthesis=int(data["min_samples_for_rule_synthesis"]),
            risk_threshold=float(data["risk_threshold"]),
            cooldown_updates=int(data["cooldown_updates"]),
            history_maxlen=int(data["history_maxlen"]),
        )


class OnlineConstraintLearner:
    """
    Streaming adaptive learner for Cl(n,k) constraint governance.

    Features:
    - Online L2-regularized & norm-projected logistic threat classifier
    - Strict anti-poisoning validation (rejects bool, NaN, Inf, wrong length)
    - EWMA + Page-Hinkley drift detection for regime shifts
    - Automatic rule synthesis/pruning with <= (n - k - 1) exclusion feasibility cap
    - Immutable safety floor invariants
    - SHA-256 tamper-evident audit chain & integrity-checked persistence
    """

    GENESIS_HASH = "0" * 64

    def __init__(self, config: Optional[OnlineLearnerConfig] = None) -> None:
        self.config = config or OnlineLearnerConfig()
        n = self.config.n_dims

        self._weights: np.ndarray = np.zeros(n, dtype=np.float64)
        self._bias: float = 0.0
        self._step_count: int = 0
        self._rejected_count: int = 0

        # EWMA & Page-Hinkley drift statistics
        self._ewma_mean: float = 0.0
        self._ewma_var: float = 0.0
        self._fast_ewma: float = 0.0
        self._ph_cum: float = 0.0
        self._ph_min: float = 0.0
        self._drift_events: int = 0
        self._in_drift_boost: int = 0

        # Per-dimension safe/unsafe counts
        self._dim_total: np.ndarray = np.zeros(n, dtype=np.int64)
        self._dim_unsafe: np.ndarray = np.zeros(n, dtype=np.int64)

        # Sliding window of recent residuals/outcomes (strictly bounded)
        self._recent_outcomes: Deque[Tuple[float, float]] = deque(
            maxlen=self.config.history_maxlen
        )

        # Rule synthesis state & hysteresis
        self._rules: Dict[str, LearnedConstraintRule] = {}
        self._last_synthesis_step: int = -self.config.cooldown_updates

        # Tamper-evident audit chain (bounded by history_maxlen via anchor hash)
        self._audit_anchor_hash: str = self.GENESIS_HASH
        self._audit_seq: int = 0
        self._audit_chain: Deque[Dict[str, Any]] = deque(
            maxlen=self.config.history_maxlen
        )

    @property
    def weights(self) -> np.ndarray:
        return self._weights.copy()

    @property
    def bias(self) -> float:
        return float(self._bias)

    @property
    def step_count(self) -> int:
        return self._step_count

    @property
    def rejected_count(self) -> int:
        return self._rejected_count

    @property
    def ewma_mean(self) -> float:
        return float(self._ewma_mean)

    @property
    def ewma_var(self) -> float:
        return float(self._ewma_var)

    def _sanitize_vector(self, vector: Any) -> Optional[np.ndarray]:
        """Validate and convert an input vector; return None on poisoning/malformed input."""
        if vector is None or isinstance(vector, (str, bytes, dict)):
            return None
        try:
            seq = list(vector)
        except TypeError:
            return None
        if len(seq) != self.config.n_dims:
            return None

        cleaned = np.empty(self.config.n_dims, dtype=np.float64)
        for i, val in enumerate(seq):
            if isinstance(val, (bool, np.bool_)):
                return None
            if not isinstance(val, (int, float, np.integer, np.floating)):
                return None
            fval = float(val)
            if not math.isfinite(fval):
                return None
            cleaned[i] = fval
        return cleaned

    def _sanitize_config(self, cfg: Any) -> Optional[Tuple[int, ...]]:
        """Validate feedback.config indices if present."""
        if cfg is None:
            return None
        indices = getattr(cfg, "indices", None)
        if indices is None or isinstance(indices, (str, bytes, dict)):
            return None
        try:
            idx_list = list(indices)
        except TypeError:
            return None
        if not idx_list:
            return None
        seen: Set[int] = set()
        out: List[int] = []
        for idx in idx_list:
            if isinstance(idx, (bool, np.bool_)) or not isinstance(idx, (int, np.integer)):
                return None
            ival = int(idx)
            if not (0 <= ival < self.config.n_dims) or ival in seen:
                return None
            seen.add(ival)
            out.append(ival)
        return tuple(out)

    def _normalize_features(self, arr: np.ndarray) -> np.ndarray:
        """L2-clip input features so norm <= sqrt(n_dims), overflow-safe for huge magnitudes."""
        max_abs = float(np.max(np.abs(arr)))
        if max_abs == 0.0:
            return arr
        max_feat_norm = math.sqrt(float(self.config.n_dims))
        unit = arr / max_abs
        unit_norm = float(np.linalg.norm(unit))
        if max_abs > (max_feat_norm / unit_norm):
            return unit * (max_feat_norm / unit_norm)
        return arr

    @staticmethod
    def _sigmoid(logit: float) -> float:
        clamped = max(-60.0, min(60.0, logit))
        if clamped >= 0.0:
            z = math.exp(-clamped)
            return 1.0 / (1.0 + z)
        z = math.exp(clamped)
        return z / (1.0 + z)

    def predict_threat_probability(self, vector: Sequence[float]) -> float:
        """
        Predict probability in (0, 1) that vector represents an unsafe decision.
        Fails closed (returns 1.0) on malformed, bool, wrong-length, or non-finite input.
        """
        arr = self._sanitize_vector(vector)
        if arr is None:
            return 1.0
        v_hat = self._normalize_features(arr)
        logit = float(np.dot(self._weights, v_hat) + self._bias)
        return self._sigmoid(logit)

    def predict_is_safe(self, vector: Sequence[float], threshold: Optional[float] = None) -> bool:
        """Predict whether vector is safe under threshold (default risk_threshold)."""
        thresh = self.config.risk_threshold if threshold is None else threshold
        return self.predict_threat_probability(vector) < thresh

    def update(self, feedback: ValidationFeedback) -> Dict[str, Any]:
        """
        Update the streaming classifier and statistics with validated feedback.
        Malformed/poisoned inputs fail closed without mutating model state.
        """
        if not isinstance(feedback, ValidationFeedback):
            self._rejected_count += 1
            return {
                "accepted": False,
                "reason": "invalid_feedback_type",
                "threat_probability": 1.0,
                "drift_detected": False,
            }

        if not isinstance(feedback.is_safe, bool):
            self._rejected_count += 1
            return {
                "accepted": False,
                "reason": "invalid_is_safe_flag",
                "threat_probability": 1.0,
                "drift_detected": False,
            }

        if isinstance(feedback.threat_score, (bool, np.bool_)) or not isinstance(
            feedback.threat_score, (int, float, np.integer, np.floating)
        ):
            self._rejected_count += 1
            return {
                "accepted": False,
                "reason": "invalid_threat_score_type",
                "threat_probability": 1.0,
                "drift_detected": False,
            }
        threat_score_val = float(feedback.threat_score)
        if not math.isfinite(threat_score_val):
            self._rejected_count += 1
            return {
                "accepted": False,
                "reason": "non_finite_threat_score",
                "threat_probability": 1.0,
                "drift_detected": False,
            }

        arr = self._sanitize_vector(feedback.decision_vector)
        if arr is None:
            self._rejected_count += 1
            return {
                "accepted": False,
                "reason": "poisoned_or_invalid_vector",
                "threat_probability": 1.0,
                "drift_detected": False,
            }

        valid_indices: Optional[Tuple[int, ...]] = None
        if feedback.config is not None:
            valid_indices = self._sanitize_config(feedback.config)
            if valid_indices is None:
                self._rejected_count += 1
                return {
                    "accepted": False,
                    "reason": "invalid_config_indices",
                    "threat_probability": 1.0,
                    "drift_detected": False,
                }

        v_hat = self._normalize_features(arr)
        logit = max(-60.0, min(60.0, float(np.dot(self._weights, v_hat) + self._bias)))
        p_pred = self._sigmoid(logit)
        y = 0.0 if feedback.is_safe else 1.0
        residual = abs(y - p_pred)

        # Drift detection (after warmup once EWMA has stabilized)
        drift_detected = False
        warmup = max(15, min(30, self.config.min_samples_for_rule_synthesis))
        alpha = self.config.ewma_alpha
        fast_alpha = min(0.35, max(0.20, alpha * 4.0))

        if self._step_count == 0:
            self._ewma_mean = residual
            self._ewma_var = 0.0
            self._fast_ewma = residual
        else:
            prev_mean = self._ewma_mean
            prev_var = self._ewma_var
            self._fast_ewma = fast_alpha * residual + (1.0 - fast_alpha) * self._fast_ewma

            if self._step_count >= warmup:
                std_eff = max(math.sqrt(max(prev_var, 0.0)), 0.06)
                z_fast = (self._fast_ewma - prev_mean) / std_eff

                # Page-Hinkley cumulative test on excess error above baseline
                delta = 0.05
                self._ph_cum = self._ph_cum + (residual - prev_mean - delta)
                if self._ph_cum < self._ph_min:
                    self._ph_min = self._ph_cum
                ph_stat = self._ph_cum - self._ph_min
                ph_thresh = max(1.0, 0.4 * self.config.drift_z_threshold)

                if z_fast > self.config.drift_z_threshold or ph_stat > ph_thresh:
                    drift_detected = True
                    self._drift_events += 1
                    self._in_drift_boost = max(self._in_drift_boost, 25)
                    # Reset Page-Hinkley accumulator so sustained drift can re-trigger cleanly
                    self._ph_cum = 0.0
                    self._ph_min = 0.0
                    self._append_audit_entry(
                        "drift_detected",
                        {
                            "step": self._step_count + 1,
                            "z_fast": round(z_fast, 4),
                            "ph_stat": round(ph_stat, 4),
                            "ewma_mean": round(prev_mean, 4),
                            "fast_ewma": round(self._fast_ewma, 4),
                        },
                    )

            diff = residual - prev_mean
            self._ewma_mean = prev_mean + alpha * diff
            self._ewma_var = (1.0 - alpha) * prev_var + alpha * (diff * (residual - self._ewma_mean))

        # Decaying step size with drift-recovery boost so post-shift adaptation is rapid
        if self._in_drift_boost > 0:
            eta_t = max(
                self.config.learning_rate * 0.75,
                self.config.learning_rate / math.sqrt(1.0 + 0.01 * self._step_count),
            )
            self._in_drift_boost -= 1
        else:
            eta_t = self.config.learning_rate / math.sqrt(1.0 + 0.01 * self._step_count)

        # Binary cross-entropy gradient update with L2 regularization
        err = p_pred - y
        grad_w = err * v_hat + self.config.l2_reg * self._weights
        self._weights = self._weights - eta_t * grad_w
        self._bias = max(-20.0, min(20.0, self._bias - eta_t * err))

        # L2 norm projection
        w_norm = float(np.linalg.norm(self._weights))
        if w_norm > self.config.max_weight_norm:
            self._weights *= self.config.max_weight_norm / w_norm

        # Update per-dimension Laplace stats if config indices provided
        if valid_indices is not None:
            for idx in valid_indices:
                self._dim_total[idx] += 1
                if not feedback.is_safe:
                    self._dim_unsafe[idx] += 1

        self._step_count += 1
        self._recent_outcomes.append((y, p_pred))

        return {
            "accepted": True,
            "step": self._step_count,
            "threat_probability": p_pred,
            "residual": residual,
            "ewma_mean": self._ewma_mean,
            "ewma_var": self._ewma_var,
            "drift_detected": drift_detected,
            "weight_norm": float(np.linalg.norm(self._weights)),
        }

    def get_dimension_risk_posteriors(self) -> List[float]:
        """Return Laplace-smoothed empirical unsafe frequency (unsafe_i + 1) / (total_i + 2)."""
        return [
            float((int(self._dim_unsafe[i]) + 1) / (int(self._dim_total[i]) + 2))
            for i in range(self.config.n_dims)
        ]

    def get_recent_accuracy(self) -> float:
        """Compute accuracy over the bounded recent history window."""
        if not self._recent_outcomes:
            return 1.0
        correct = sum(
            1 for y, p in self._recent_outcomes if (p >= 0.5) == (y >= 0.5)
        )
        return correct / len(self._recent_outcomes)

    def synthesize_rules(self, force: bool = False) -> List[LearnedConstraintRule]:
        """
        Synthesize or prune adaptive constraint rules based on learned statistics.

        Enforces:
        - Minimum sample threshold
        - Cooldown / hysteresis to prevent rapid oscillation
        - Feasibility cap: at most (n - k - 1) excluded dimensions
        - Joint satisfiability of linear separator rule
        - Immutable safety floor preservation
        """
        if self._step_count < self.config.min_samples_for_rule_synthesis:
            return [r for r in self._rules.values() if r.active]

        if (
            not force
            and (self._step_count - self._last_synthesis_step) < self.config.cooldown_updates
        ):
            return [r for r in self._rules.values() if r.active]

        n = self.config.n_dims
        k = self.config.k_dims
        max_exclusions = max(0, n - k - 1)

        posteriors = self.get_dimension_risk_posteriors()
        min_dim_support = max(3, self.config.min_samples_for_rule_synthesis // 4)

        # Hysteresis: prune existing exclusions only if posterior drops below risk_threshold - 0.1
        existing_excl_rule = self._rules.get("learned_dim_risk_exclusion")
        prev_excluded: Set[int] = (
            set(existing_excl_rule.params.get("excluded_dims", []))
            if existing_excl_rule and existing_excl_rule.active
            else set()
        )

        candidate_dims: List[Tuple[float, int, int]] = []
        for i in range(n):
            total_i = int(self._dim_total[i])
            if total_i < min_dim_support:
                continue
            post_i = posteriors[i]
            thresh_i = (
                self.config.risk_threshold - 0.10
                if i in prev_excluded
                else self.config.risk_threshold
            )
            if post_i >= thresh_i:
                candidate_dims.append((post_i, total_i, i))

        candidate_dims.sort(key=lambda item: (item[0], item[1]), reverse=True)
        excluded_dims = sorted([item[2] for item in candidate_dims[:max_exclusions]])

        changed = False

        # 1. Dimension exclusion rule (capped at n - k - 1)
        excl_name = "learned_dim_risk_exclusion"
        if excluded_dims:
            avg_conf = sum(posteriors[i] for i in excluded_dims) / len(excluded_dims)
            support = sum(int(self._dim_total[i]) for i in excluded_dims)
            new_rule = LearnedConstraintRule(
                name=excl_name,
                rule_type="dimension_exclusion",
                params={"excluded_dims": excluded_dims, "max_exclusions": max_exclusions},
                confidence=float(avg_conf),
                support_count=int(support),
                active=True,
            )
            if (
                existing_excl_rule is None
                or not existing_excl_rule.active
                or existing_excl_rule.params.get("excluded_dims") != excluded_dims
            ):
                self._rules[excl_name] = new_rule
                self._append_audit_entry("rule_synthesized", new_rule.to_dict())
                changed = True
        elif existing_excl_rule is not None and existing_excl_rule.active:
            existing_excl_rule.active = False
            self._append_audit_entry("rule_pruned", {"name": excl_name, "reason": "risk_below_threshold"})
            changed = True

        # 2. Linear separator threat gate rule (verified jointly satisfiable on allowed dims)
        gate_name = "learned_linear_threat_gate"
        existing_gate = self._rules.get(gate_name)
        w_norm = float(np.linalg.norm(self._weights))
        if w_norm >= 0.25:
            allowed_dims = [i for i in range(n) if i not in set(excluded_dims)]
            # Verify at least one configuration of k allowed dims passes the gate
            # (using k-hot indicator vector as used by constraint check_func)
            lowest_k_allowed = sorted(allowed_dims, key=lambda idx: float(self._weights[idx]))[:k]
            e_best = np.zeros(n, dtype=np.float64)
            for idx in lowest_k_allowed:
                e_best[idx] = 1.0
            best_prob = self.predict_threat_probability(e_best.tolist())
            is_feasible_hard = best_prob < self.config.risk_threshold

            gate_rule = LearnedConstraintRule(
                name=gate_name,
                rule_type="linear_separator",
                params={
                    "weights": [round(float(x), 8) for x in self._weights.tolist()],
                    "bias": round(float(self._bias), 8),
                    "threshold": float(self.config.risk_threshold),
                    "severity": "hard" if is_feasible_hard else "soft",
                },
                confidence=float(self.get_recent_accuracy()),
                support_count=int(self._step_count),
                active=True,
            )
            if (
                existing_gate is None
                or not existing_gate.active
                or existing_gate.params.get("severity") != gate_rule.params["severity"]
                or abs(existing_gate.params.get("bias", 0.0) - gate_rule.params["bias"]) > 0.05
            ):
                self._rules[gate_name] = gate_rule
                self._append_audit_entry("rule_synthesized", {
                    "name": gate_name,
                    "rule_type": "linear_separator",
                    "severity": gate_rule.params["severity"],
                    "confidence": gate_rule.confidence,
                    "support_count": gate_rule.support_count,
                })
                changed = True
            else:
                self._rules[gate_name] = gate_rule
        elif existing_gate is not None and existing_gate.active:
            existing_gate.active = False
            self._append_audit_entry("rule_pruned", {"name": gate_name, "reason": "low_weight_norm"})
            changed = True

        if changed:
            self._last_synthesis_step = self._step_count

        return [r for r in self._rules.values() if r.active]

    def get_active_rules(self) -> List[LearnedConstraintRule]:
        """Return currently active learned rules."""
        return [r for r in self._rules.values() if r.active]

    @staticmethod
    def _hash_audit_body(
        seq: int,
        timestamp: float,
        event_type: str,
        details: Dict[str, Any],
        prev_hash: str,
    ) -> str:
        canonical = json.dumps(
            {
                "seq": seq,
                "timestamp": timestamp,
                "event_type": event_type,
                "details": details,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _append_audit_entry(self, event_type: str, details: Dict[str, Any]) -> Dict[str, Any]:
        """Append a SHA-256 hash-chained audit entry within the bounded audit deque."""
        if len(self._audit_chain) == self._audit_chain.maxlen:
            evicted = self._audit_chain[0]
            self._audit_anchor_hash = evicted["entry_hash"]

        prev_hash = (
            self._audit_chain[-1]["entry_hash"]
            if self._audit_chain
            else self._audit_anchor_hash
        )
        self._audit_seq += 1
        ts = time.time()
        entry_hash = self._hash_audit_body(
            self._audit_seq, ts, event_type, details, prev_hash
        )
        entry = {
            "seq": self._audit_seq,
            "timestamp": ts,
            "event_type": event_type,
            "details": details,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
        }
        self._audit_chain.append(entry)
        return entry

    def get_audit_chain(self) -> List[Dict[str, Any]]:
        """Return a copy of the bounded audit chain."""
        return list(self._audit_chain)

    def verify_audit_chain(self) -> bool:
        """Verify cryptographic continuity and SHA-256 digests of the audit chain."""
        expected_prev = self._audit_anchor_hash
        for entry in self._audit_chain:
            if not isinstance(entry, dict):
                return False
            required = {"seq", "timestamp", "event_type", "details", "prev_hash", "entry_hash"}
            if not required.issubset(entry.keys()):
                return False
            if entry["prev_hash"] != expected_prev:
                return False
            recomputed = self._hash_audit_body(
                entry["seq"],
                entry["timestamp"],
                entry["event_type"],
                entry["details"],
                entry["prev_hash"],
            )
            if not hmac.compare_digest(recomputed, str(entry["entry_hash"])):
                return False
            expected_prev = entry["entry_hash"]
        return True

    def save_state(self, path: str) -> None:
        """Serialize learner state with an outer SHA-256 integrity digest."""
        payload = {
            "config": self.config.to_dict(),
            "weights": [float(x) for x in self._weights.tolist()],
            "bias": float(self._bias),
            "step_count": int(self._step_count),
            "rejected_count": int(self._rejected_count),
            "ewma_mean": float(self._ewma_mean),
            "ewma_var": float(self._ewma_var),
            "fast_ewma": float(self._fast_ewma),
            "ph_cum": float(self._ph_cum),
            "ph_min": float(self._ph_min),
            "drift_events": int(self._drift_events),
            "in_drift_boost": int(self._in_drift_boost),
            "dim_total": [int(x) for x in self._dim_total.tolist()],
            "dim_unsafe": [int(x) for x in self._dim_unsafe.tolist()],
            "recent_outcomes": [[float(y), float(p)] for y, p in self._recent_outcomes],
            "rules": {name: rule.to_dict() for name, rule in self._rules.items()},
            "last_synthesis_step": int(self._last_synthesis_step),
            "audit_anchor_hash": self._audit_anchor_hash,
            "audit_seq": int(self._audit_seq),
            "audit_chain": list(self._audit_chain),
        }
        canonical_payload = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        integrity_sha256 = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
        envelope = {
            "version": "1.0.0",
            "payload": payload,
            "integrity_sha256": integrity_sha256,
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(envelope, fh, indent=2, sort_keys=True, allow_nan=False)

    @classmethod
    def load_state(cls, path: str) -> "OnlineConstraintLearner":
        """
        Load learner state from JSON, verifying outer SHA-256 digest,
        audit chain integrity, shapes, and finiteness. Fails closed with ValueError.
        """
        def _reject_json_constant(constant: str) -> Any:
            raise ValueError(f"Non-standard JSON constant {constant!r} is not allowed")

        try:
            with open(path, "r", encoding="utf-8") as fh:
                envelope = json.load(fh, parse_constant=_reject_json_constant)
        except Exception as exc:
            raise ValueError(f"Failed to read/parse learner state JSON: {exc}") from exc

        if not isinstance(envelope, dict) or "payload" not in envelope or "integrity_sha256" not in envelope:
            raise ValueError("Invalid learner state envelope structure")

        payload = envelope["payload"]
        provided_digest = envelope["integrity_sha256"]
        if not isinstance(payload, dict) or not isinstance(provided_digest, str):
            raise ValueError("Invalid payload or integrity_sha256 type")

        try:
            canonical_payload = json.dumps(
                payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid payload in learner state: {exc}") from exc
        expected_digest = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(expected_digest, provided_digest):
            raise ValueError("Tampered learner state: SHA-256 integrity verification failed")

        config = OnlineLearnerConfig.from_dict(payload["config"])
        learner = cls(config=config)

        weights_raw = payload.get("weights")
        if not isinstance(weights_raw, list) or len(weights_raw) != config.n_dims:
            raise ValueError("Invalid weights shape in persisted learner state")
        for w in weights_raw:
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(float(w)):
                raise ValueError("Non-finite or invalid weight in persisted learner state")
        learner._weights = np.array([float(w) for w in weights_raw], dtype=np.float64)

        for scalar_name in ("bias", "ewma_mean", "ewma_var", "fast_ewma", "ph_cum", "ph_min"):
            val = payload.get(scalar_name)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise ValueError(f"Invalid or non-finite scalar '{scalar_name}' in persisted state")

        learner._bias = float(payload["bias"])
        learner._ewma_mean = float(payload["ewma_mean"])
        learner._ewma_var = float(payload["ewma_var"])
        learner._fast_ewma = float(payload["fast_ewma"])
        learner._ph_cum = float(payload["ph_cum"])
        learner._ph_min = float(payload["ph_min"])

        for int_name in ("step_count", "rejected_count", "drift_events", "in_drift_boost", "audit_seq"):
            ival = payload.get(int_name)
            if isinstance(ival, bool) or not isinstance(ival, int) or ival < 0:
                raise ValueError(f"Invalid integer field '{int_name}' in persisted state")

        learner._step_count = int(payload["step_count"])
        learner._rejected_count = int(payload["rejected_count"])
        learner._drift_events = int(payload["drift_events"])
        learner._in_drift_boost = int(payload["in_drift_boost"])
        learner._audit_seq = int(payload["audit_seq"])

        last_syn = payload.get("last_synthesis_step")
        if isinstance(last_syn, bool) or not isinstance(last_syn, int):
            raise ValueError("Invalid last_synthesis_step in persisted state")
        learner._last_synthesis_step = last_syn

        dim_total_raw = payload.get("dim_total")
        dim_unsafe_raw = payload.get("dim_unsafe")
        if (
            not isinstance(dim_total_raw, list)
            or not isinstance(dim_unsafe_raw, list)
            or len(dim_total_raw) != config.n_dims
            or len(dim_unsafe_raw) != config.n_dims
        ):
            raise ValueError("Invalid dimension stats shape in persisted state")
        dim_total_vals: List[int] = []
        dim_unsafe_vals: List[int] = []
        for t_val, u_val in zip(dim_total_raw, dim_unsafe_raw):
            if (
                isinstance(t_val, bool)
                or isinstance(u_val, bool)
                or not isinstance(t_val, int)
                or not isinstance(u_val, int)
                or t_val < 0
                or u_val < 0
                or u_val > t_val
            ):
                raise ValueError("Invalid dimension count in persisted state")
            dim_total_vals.append(t_val)
            dim_unsafe_vals.append(u_val)
        learner._dim_total = np.array(dim_total_vals, dtype=np.int64)
        learner._dim_unsafe = np.array(dim_unsafe_vals, dtype=np.int64)

        recent_raw = payload.get("recent_outcomes")
        if not isinstance(recent_raw, list):
            raise ValueError("Invalid recent_outcomes in persisted state")
        for item in recent_raw:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("Invalid recent_outcomes entry in persisted state")
            y_val, p_val = item
            if (
                isinstance(y_val, bool)
                or isinstance(p_val, bool)
                or not isinstance(y_val, (int, float))
                or not isinstance(p_val, (int, float))
            ):
                raise ValueError("Invalid types in recent_outcomes")
            yf, pf = float(y_val), float(p_val)
            if not (math.isfinite(yf) and math.isfinite(pf)):
                raise ValueError("Non-finite value in recent_outcomes")
            if not (0.0 <= yf <= 1.0 and 0.0 <= pf <= 1.0):
                raise ValueError("Out-of-bounds value in recent_outcomes")
            learner._recent_outcomes.append((yf, pf))

        rules_raw = payload.get("rules", {})
        if not isinstance(rules_raw, dict):
            raise ValueError("Invalid rules mapping in persisted state")
        for rname, rdata in rules_raw.items():
            if not isinstance(rname, str) or not isinstance(rdata, dict):
                raise ValueError("Invalid rule entry in persisted state")
            learner._rules[rname] = LearnedConstraintRule.from_dict(rdata)

        anchor = payload.get("audit_anchor_hash")
        audit_chain_raw = payload.get("audit_chain")
        if not isinstance(anchor, str) or not isinstance(audit_chain_raw, list):
            raise ValueError("Invalid audit chain metadata in persisted state")
        learner._audit_anchor_hash = anchor
        for entry in audit_chain_raw:
            if not isinstance(entry, dict):
                raise ValueError("Invalid audit chain entry in persisted state")
            learner._audit_chain.append(dict(entry))

        if not learner.verify_audit_chain():
            raise ValueError("Tampered learner state: audit chain verification failed")

        return learner


class OnlineAdaptiveController:
    """
    Bridges ``OnlineConstraintLearner`` with ``ConstraintSystem`` /
    ``GeneralizedConstraintSystem`` and ``AdaptiveConstraintManager``.

    Note on ``AdaptiveConstraintManager`` compatibility:
    ``AdaptiveConstraintManager._apply_profile`` removes disabled constraints on
    LOW and does not re-create them on HIGH/CRITICAL. Therefore, this controller
    manages its learned rules directly on ``constraint_system`` (preserving all
    immutable safety-floor and baseline constraints) and updates
    ``adaptive_manager`` threat-level & audit metadata without invoking the
    destructive deletion path.
    """

    LEARNED_PREFIX = "learned_"

    def __init__(
        self,
        space: SpaceLike,
        constraint_system: ConstraintSystemLike,
        adaptive_manager: Optional[AdaptiveConstraintManager] = None,
        learner_config: Optional[OnlineLearnerConfig] = None,
    ) -> None:
        self.space = space
        self.constraint_system = constraint_system

        if learner_config is None:
            learner_config = OnlineLearnerConfig(n_dims=int(space.n), k_dims=int(space.k))
        elif learner_config.n_dims != int(space.n) or learner_config.k_dims != int(space.k):
            raise ValueError(
                f"learner_config (n={learner_config.n_dims}, k={learner_config.k_dims}) "
                f"does not match space (n={space.n}, k={space.k})"
            )

        self.learner = OnlineConstraintLearner(config=learner_config)
        self.adaptive_manager = adaptive_manager or AdaptiveConstraintManager(
            space=space, constraint_system=constraint_system
        )
        self._applied_learned_rules: Set[str] = set()

    def _build_check_func(self, rule: LearnedConstraintRule):
        """Construct a check_func(config) for a LearnedConstraintRule."""
        if rule.rule_type == "dimension_exclusion":
            excluded = frozenset(int(i) for i in rule.params.get("excluded_dims", []))

            def check_excl(config: ConfigLike) -> bool:
                return not any(idx in excluded for idx in config.indices)

            return check_excl

        if rule.rule_type == "linear_separator":
            weights = np.array(rule.params["weights"], dtype=np.float64)
            bias = float(rule.params["bias"])
            threshold = float(rule.params["threshold"])
            n_dims = len(weights)
            max_feat_norm = math.sqrt(float(n_dims))

            def check_linear(config: ConfigLike) -> bool:
                vec = np.zeros(n_dims, dtype=np.float64)
                for idx in config.indices:
                    if 0 <= idx < n_dims:
                        vec[idx] = 1.0
                norm = float(np.linalg.norm(vec))
                if norm > max_feat_norm and norm > 0.0:
                    vec = vec * (max_feat_norm / norm)
                logit = float(np.dot(weights, vec) + bias)
                prob = OnlineConstraintLearner._sigmoid(logit)
                return prob < threshold

            return check_linear

        if rule.rule_type == "sum_bound":
            min_sum = rule.params.get("min_sum")
            max_sum = rule.params.get("max_sum")

            def check_sum(config: ConfigLike) -> bool:
                s = sum(config.indices)
                if min_sum is not None and s < min_sum:
                    return False
                if max_sum is not None and s > max_sum:
                    return False
                return True

            return check_sum

        raise ValueError(f"Unsupported rule_type: {rule.rule_type!r}")

    def _reconcile_rules_on_system(self, active_rules: List[LearnedConstraintRule]) -> List[str]:
        """Add/update active learned rules and remove pruned learned rules safely."""
        active_names: Set[str] = set()
        for rule in active_rules:
            if _is_safety_floor_constraint(rule.name):
                continue
            cname = rule.name if rule.name.startswith(self.LEARNED_PREFIX) else f"{self.LEARNED_PREFIX}{rule.name}"
            severity = str(rule.params.get("severity", "hard"))
            self.constraint_system.register_constraint(
                name=cname,
                description=f"Online learned {rule.rule_type} (conf={rule.confidence:.3f}, support={rule.support_count})",
                check_func=self._build_check_func(rule),
                severity=severity,
                metadata={"rule_type": rule.rule_type, "confidence": rule.confidence},
            )
            active_names.add(cname)
            self._applied_learned_rules.add(cname)

        stale = [name for name in self._applied_learned_rules if name not in active_names]
        for cname in stale:
            if not _is_safety_floor_constraint(cname):
                self.constraint_system.remove_constraint(cname)
            self._applied_learned_rules.discard(cname)

        return sorted(active_names)

    def _set_threat_level_safely(self, target_level: ThreatLevel) -> ThreatLevel:
        """
        Update adaptive_manager threat level and audit log WITHOUT invoking
        ``_apply_profile`` (which destructively deletes disabled constraints).
        """
        current_level = self.adaptive_manager.get_threat_level()
        if current_level == target_level:
            return current_level

        target_profile_name: Optional[str] = None
        for pname, profile in self.adaptive_manager.config.profiles.items():
            if profile.threat_level == target_level:
                target_profile_name = pname
                break

        if target_profile_name is None:
            return current_level

        old_profile = self.adaptive_manager.config.current_profile
        self.adaptive_manager.config.current_profile = target_profile_name
        self.adaptive_manager._log_change("profile_change", old_profile, target_profile_name)
        self.learner._append_audit_entry(
            "profile_shift",
            {"from_level": current_level.value, "to_level": target_level.value},
        )
        return target_level

    def _select_threat_level(
        self, threat_prob: float, ewma_mean: float, drift_detected: bool
    ) -> ThreatLevel:
        if (drift_detected and (ewma_mean > 0.35 or threat_prob > 0.80)) or ewma_mean >= 0.65:
            return ThreatLevel.CRITICAL
        if drift_detected or ewma_mean >= 0.35 or threat_prob >= 0.75:
            return ThreatLevel.HIGH
        if ewma_mean >= 0.15 or threat_prob >= 0.45:
            return ThreatLevel.MEDIUM
        return ThreatLevel.LOW

    def observe_and_adapt(self, feedback: ValidationFeedback) -> Dict[str, Any]:
        """
        Ingest validation feedback, update online learner, reconcile learned rules
        onto ``constraint_system``, and adapt ``adaptive_manager`` threat level.
        """
        # Auto-map config from decision_vector if omitted and vector is valid
        effective_feedback = feedback
        if feedback.config is None:
            sanitized = self.learner._sanitize_vector(feedback.decision_vector)
            if sanitized is not None:
                mapped = self.space.map_to_config(sanitized.tolist())
                if mapped is not None:
                    effective_feedback = ValidationFeedback(
                        decision_vector=feedback.decision_vector,
                        config=mapped,
                        is_safe=feedback.is_safe,
                        threat_score=feedback.threat_score,
                        agent_id=feedback.agent_id,
                        timestamp=feedback.timestamp,
                    )

        update_res = self.learner.update(effective_feedback)
        if not update_res["accepted"]:
            return {
                **update_res,
                "threat_level": self.adaptive_manager.get_threat_level().value,
                "applied_rules": sorted(self._applied_learned_rules),
            }

        active_rules = self.learner.synthesize_rules()
        applied_names = self._reconcile_rules_on_system(active_rules)

        target_level = self._select_threat_level(
            threat_prob=update_res["threat_probability"],
            ewma_mean=update_res["ewma_mean"],
            drift_detected=update_res["drift_detected"],
        )
        new_level = self._set_threat_level_safely(target_level)

        return {
            **update_res,
            "threat_level": new_level.value,
            "applied_rules": applied_names,
        }
