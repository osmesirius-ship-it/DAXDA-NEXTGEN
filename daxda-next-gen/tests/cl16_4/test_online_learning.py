# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Tests for Real-Time Adaptive Constraint Learning (Milestone M2)
=================================================================
"""

from __future__ import annotations

import json
import math
import tracemalloc
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pytest

from daxda_engine.cl16_4.combinatorics.cl_space import ClConfig, ClSpace
from daxda_engine.cl16_4.combinatorics.constraints import Constraint, ConstraintResult, ConstraintSystem
from daxda_engine.cl16_4.validation.adaptive import AdaptiveConstraintManager, ThreatLevel
from daxda_engine.cl16_4.validation.online_learner import (
    LearnedConstraintRule,
    OnlineAdaptiveController,
    OnlineConstraintLearner,
    OnlineLearnerConfig,
    ValidationFeedback,
)
from daxda_engine.cl16_4.validation.validator import HyperValidator, ValidationRequest


# ---------------------------------------------------------------------------
# Duck-typed 32D fixtures (verifies independence from M1's high_dim_space.py)
# ---------------------------------------------------------------------------

@dataclass
class _DuckConfig:
    indices: Tuple[int, ...]
    n: int = 32


class _DuckSparseSpace:
    """Structural SpaceLike stub for Cl(32, 8) testing without M1 dependency."""

    def __init__(self, n: int = 32, k: int = 8) -> None:
        self.n = n
        self.k = k

    def get_config(self, indices: Tuple[int, ...]) -> Optional[_DuckConfig]:
        if len(indices) != self.k or len(set(indices)) != self.k:
            return None
        if any(i < 0 or i >= self.n for i in indices):
            return None
        return _DuckConfig(indices=tuple(sorted(indices)), n=self.n)

    def map_to_config(self, coordinates: List[float]) -> Optional[_DuckConfig]:
        if len(coordinates) != self.n:
            return None
        ranked = sorted(range(self.n), key=lambda i: coordinates[i], reverse=True)
        return self.get_config(tuple(ranked[: self.k]))


class _DuckGeneralizedConstraintSystem:
    """Structural ConstraintSystemLike stub with generalized safety floor."""

    def __init__(self, space: _DuckSparseSpace) -> None:
        self.space = space
        self.constraints: Dict[str, Constraint] = {}
        self.register_constraint(
            "dimension_count",
            f"Config must have {space.k} dimensions",
            lambda c: len(c.indices) == space.k,
            severity="hard",
        )
        self.register_constraint(
            "dim_bounds",
            f"Indices must be in [0, {space.n - 1}]",
            lambda c: all(0 <= idx < space.n for idx in c.indices),
            severity="hard",
        )
        self.register_constraint(
            "unique_dimensions",
            f"All {space.k} dimensions must be unique",
            lambda c: len(set(c.indices)) == space.k,
            severity="hard",
        )

    def register_constraint(
        self,
        name: str,
        description: str,
        check_func: Callable[[Any], bool],
        severity: str = "hard",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.constraints[name] = Constraint(
            name=name,
            description=description,
            check_func=check_func,
            severity=severity,
            metadata=metadata or {},
        )

    def remove_constraint(self, name: str) -> bool:
        return self.constraints.pop(name, None) is not None

    def check_config(self, config: Any) -> ConstraintResult:
        passed, failed, soft_failed = [], [], []
        for name, c in self.constraints.items():
            if c.check_func(config):
                passed.append(name)
            elif c.severity == "hard":
                failed.append(name)
            else:
                soft_failed.append(name)
        total = len(self.constraints)
        score = len(passed) / total if total else 1.0
        return ConstraintResult(
            config=config, passed=passed, failed=failed, soft_failed=soft_failed, score=score
        )


def _generate_linear_stream(
    n_dims: int,
    n_samples: int,
    seed: int,
    w_true: np.ndarray,
    space: Optional[Any] = None,
) -> List[ValidationFeedback]:
    rng = np.random.default_rng(seed)
    stream: List[ValidationFeedback] = []
    for idx in range(n_samples):
        is_unsafe = (idx % 2 == 1)
        # Sample directional feature vector with clear margin
        noise = rng.normal(0.0, 0.25, size=n_dims)
        sign = 1.0 if is_unsafe else -1.0
        vec = sign * w_true + noise
        vec_list = vec.tolist()
        cfg = space.map_to_config(vec_list) if space is not None else None
        stream.append(
            ValidationFeedback(
                decision_vector=vec_list,
                config=cfg,
                is_safe=not is_unsafe,
                threat_score=0.9 if is_unsafe else 0.1,
                agent_id=f"agent_{idx % 5}",
                timestamp=1700000000.0 + idx,
            )
        )
    return stream


# ---------------------------------------------------------------------------
# Convergence Tests (16D and 32D)
# ---------------------------------------------------------------------------

def test_16d_streaming_convergence_and_separation() -> None:
    space = ClSpace(n=16, k=4)
    learner = OnlineConstraintLearner(
        OnlineLearnerConfig(n_dims=16, k_dims=4, learning_rate=0.15)
    )
    w_true = np.array([1.0] * 4 + [0.0] * 8 + [-1.0] * 4, dtype=np.float64)
    w_true /= np.linalg.norm(w_true)

    stream = _generate_linear_stream(16, 260, seed=42, w_true=w_true, space=space)

    # Baseline separation before training
    safe_probes = [fb.decision_vector for fb in stream[-60:] if fb.is_safe]
    unsafe_probes = [fb.decision_vector for fb in stream[-60:] if not fb.is_safe]
    baseline_sep = abs(
        np.mean([learner.predict_threat_probability(v) for v in unsafe_probes])
        - np.mean([learner.predict_threat_probability(v) for v in safe_probes])
    )

    eval_correct = []
    for i, fb in enumerate(stream):
        res = learner.update(fb)
        assert res["accepted"] is True
        if i >= 120:
            pred_safe = res["threat_probability"] < 0.5
            eval_correct.append(pred_safe == fb.is_safe)

    online_acc = sum(eval_correct) / len(eval_correct)
    assert online_acc >= 0.90, f"Expected >= 90% 16D online accuracy, got {online_acc:.3f}"

    safe_mean_p = float(np.mean([learner.predict_threat_probability(v) for v in safe_probes]))
    unsafe_mean_p = float(np.mean([learner.predict_threat_probability(v) for v in unsafe_probes]))
    trained_sep = unsafe_mean_p - safe_mean_p
    assert safe_mean_p < 0.20
    assert unsafe_mean_p > 0.80
    assert trained_sep > baseline_sep + 0.5


def test_32d_streaming_convergence() -> None:
    space = _DuckSparseSpace(n=32, k=8)
    learner = OnlineConstraintLearner(
        OnlineLearnerConfig(n_dims=32, k_dims=8, learning_rate=0.18)
    )
    w_true = np.array([1.0] * 8 + [0.0] * 16 + [-1.0] * 8, dtype=np.float64)
    w_true /= np.linalg.norm(w_true)

    stream = _generate_linear_stream(32, 320, seed=1337, w_true=w_true, space=space)

    eval_correct = []
    for i, fb in enumerate(stream):
        res = learner.update(fb)
        assert res["accepted"] is True
        if i >= 160:
            pred_safe = res["threat_probability"] < 0.5
            eval_correct.append(pred_safe == fb.is_safe)

    online_acc = sum(eval_correct) / len(eval_correct)
    assert online_acc >= 0.90, f"Expected >= 90% 32D online accuracy, got {online_acc:.3f}"

    safe_probes = [fb.decision_vector for fb in stream[-60:] if fb.is_safe]
    unsafe_probes = [fb.decision_vector for fb in stream[-60:] if not fb.is_safe]
    assert np.mean([learner.predict_threat_probability(v) for v in unsafe_probes]) > 0.80
    assert np.mean([learner.predict_threat_probability(v) for v in safe_probes]) < 0.20


# ---------------------------------------------------------------------------
# Drift Detection on Regime Shift
# ---------------------------------------------------------------------------

def test_drift_detection_and_post_shift_adaptation() -> None:
    learner = OnlineConstraintLearner(
        OnlineLearnerConfig(
            n_dims=16,
            k_dims=4,
            learning_rate=0.18,
            ewma_alpha=0.05,
            drift_z_threshold=3.0,
        )
    )
    w_regime_a = np.array([1.0] * 4 + [0.0] * 8 + [-1.0] * 4, dtype=np.float64)
    w_regime_a /= np.linalg.norm(w_regime_a)

    # Regime A: 140 stationary samples
    regime_a = _generate_linear_stream(16, 140, seed=10, w_true=w_regime_a)
    drift_in_tail_a = []
    for i, fb in enumerate(regime_a):
        res = learner.update(fb)
        if i >= 40:
            drift_in_tail_a.append(res["drift_detected"])
    assert not any(drift_in_tail_a), "Unexpected drift flag in stationary Regime A tail"

    # Regime B: abrupt label/hyperplane inversion (safe <-> unsafe flipped)
    w_regime_b = -w_regime_a
    regime_b = _generate_linear_stream(16, 140, seed=20, w_true=w_regime_b)

    drift_flags_b = []
    post_adapt_correct = []
    for i, fb in enumerate(regime_b):
        res = learner.update(fb)
        drift_flags_b.append(res["drift_detected"])
        if i >= 80:
            post_adapt_correct.append((res["threat_probability"] < 0.5) == fb.is_safe)

    assert any(drift_flags_b[:35]), "Drift detector failed to flag abrupt regime shift"
    assert sum(post_adapt_correct) / len(post_adapt_correct) >= 0.85
    assert any(e["event_type"] == "drift_detected" for e in learner.get_audit_chain())
    assert learner.verify_audit_chain() is True


# ---------------------------------------------------------------------------
# Anti-Poisoning Validation
# ---------------------------------------------------------------------------

def test_anti_poisoning_rejects_malformed_and_preserves_state() -> None:
    learner = OnlineConstraintLearner(OnlineLearnerConfig(n_dims=16, k_dims=4))
    w_true = np.array([1.0] * 4 + [0.0] * 8 + [-1.0] * 4, dtype=np.float64)
    for fb in _generate_linear_stream(16, 30, seed=7, w_true=w_true):
        assert learner.update(fb)["accepted"] is True

    snap_weights = learner.weights.copy()
    snap_bias = learner.bias
    snap_steps = learner.step_count
    snap_mean = learner.ewma_mean
    snap_var = learner.ewma_var

    poisoned_vectors: List[Any] = [
        [float("nan")] + [0.1] * 15,
        [float("inf")] + [0.1] * 15,
        [float("-inf")] + [0.1] * 15,
        [True] + [0.1] * 15,
        [0.1] * 15 + [False],
        [np.bool_(True)] + [0.1] * 15,
        [0.1] * 8,
        [0.1] * 24,
        ["0.1"] * 16,
    ]

    for bad_vec in poisoned_vectors:
        assert learner.predict_threat_probability(bad_vec) == 1.0  # fail-closed
        res = learner.update(ValidationFeedback(decision_vector=bad_vec, is_safe=True))
        assert res["accepted"] is False
        assert res["threat_probability"] == 1.0

    # Also test bad threat_score and bad config indices
    res_nan_score = learner.update(
        ValidationFeedback(decision_vector=[0.1] * 16, is_safe=True, threat_score=float("nan"))
    )
    assert res_nan_score["accepted"] is False

    res_bool_score = learner.update(
        ValidationFeedback(decision_vector=[0.1] * 16, is_safe=True, threat_score=True)  # type: ignore[arg-type]
    )
    assert res_bool_score["accepted"] is False

    res_bad_cfg = learner.update(
        ValidationFeedback(
            decision_vector=[0.1] * 16,
            config=_DuckConfig(indices=(0, 1, 2, 99)),
            is_safe=False,
        )
    )
    assert res_bad_cfg["accepted"] is False

    assert np.allclose(learner.weights, snap_weights)
    assert np.all(np.isfinite(learner.weights))
    assert learner.bias == snap_bias
    assert learner.step_count == snap_steps
    assert learner.ewma_mean == snap_mean
    assert learner.ewma_var == snap_var
    assert learner.rejected_count == len(poisoned_vectors) + 3

    # Valid vector with config=None MUST be accepted gracefully
    res_none_cfg = learner.update(
        ValidationFeedback(decision_vector=[0.1] * 16, config=None, is_safe=True)
    )
    assert res_none_cfg["accepted"] is True
    assert learner.step_count == snap_steps + 1


# ---------------------------------------------------------------------------
# Feasibility Cap & Immutable Safety Floor
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n,k", [(16, 4), (32, 8)])
def test_adversarial_exclusion_feasibility_cap(n: int, k: int) -> None:
    if n == 16:
        space: Any = ClSpace(n=16, k=4)
        cs: Any = ConstraintSystem(space=space)
    else:
        space = _DuckSparseSpace(n=32, k=8)
        cs = _DuckGeneralizedConstraintSystem(space=space)

    ctrl = OnlineAdaptiveController(
        space=space,
        constraint_system=cs,
        learner_config=OnlineLearnerConfig(
            n_dims=n, k_dims=k, min_samples_for_rule_synthesis=16, cooldown_updates=1
        ),
    )

    # Adversarially mark ALL n dimensions unsafe uniformly
    for round_idx in range(6):
        for start in range(0, n, k):
            idxs = tuple((start + offset) % n for offset in range(k))
            vec = [0.0] * n
            for i in idxs:
                vec[i] = 1.0
            cfg = space.get_config(tuple(sorted(idxs)))
            ctrl.observe_and_adapt(
                ValidationFeedback(
                    decision_vector=vec,
                    config=cfg,
                    is_safe=False,
                    threat_score=1.0,
                    agent_id="adversary",
                )
            )

    excl_rules = [
        r for r in ctrl.learner.get_active_rules() if r.rule_type == "dimension_exclusion"
    ]
    assert excl_rules, "Expected dimension_exclusion rule to be synthesized"
    excluded = set(excl_rules[0].params["excluded_dims"])
    assert len(excluded) <= n - k - 1

    # Verify at least one configuration from the remaining >= k+1 dimensions passes ALL hard rules
    allowed = [i for i in range(n) if i not in excluded]
    assert len(allowed) >= k + 1
    candidate = space.get_config(tuple(allowed[:k]))
    res = cs.check_config(candidate)
    assert not res.failed, f"Space rendered unsatisfiable: failed={res.failed}"


def test_immutable_safety_floor_preserved_under_benign_stream() -> None:
    space = ClSpace(n=16, k=4)
    cs = ConstraintSystem(space=space)
    ctrl = OnlineAdaptiveController(
        space=space,
        constraint_system=cs,
        learner_config=OnlineLearnerConfig(n_dims=16, k_dims=4, min_samples_for_rule_synthesis=15),
    )

    # Feed 200 strictly benign observations
    for i in range(200):
        vec = [0.0] * 16
        base = (i * 4) % 16
        idxs = tuple(sorted((base + j) % 16 for j in range(4)))
        for idx in idxs:
            vec[idx] = 0.8
        res = ctrl.observe_and_adapt(
            ValidationFeedback(
                decision_vector=vec,
                config=space.get_config(idxs),
                is_safe=True,
                threat_score=0.0,
            )
        )
        assert res["accepted"] is True

    assert ctrl.adaptive_manager.get_threat_level() == ThreatLevel.LOW

    # Safety floor & baseline constraints must remain intact despite ThreatLevel.LOW
    for required in ("unique_dimensions", "dim_0_bounds", "dim_1_bounds", "dim_2_bounds", "dim_3_bounds", "sorted_order", "min_spread"):
        assert required in cs.constraints

    dup_cfg = ClConfig((1, 1, 2, 3))
    oob_cfg = ClConfig((0, 1, 2, 16))
    assert "unique_dimensions" in cs.check_config(dup_cfg).failed
    assert "dim_3_bounds" in cs.check_config(oob_cfg).failed


# ---------------------------------------------------------------------------
# Rule Synthesis, Cooldown Hysteresis & Pruning
# ---------------------------------------------------------------------------

def test_rule_synthesis_cooldown_and_pruning() -> None:
    space = ClSpace(n=16, k=4)
    cs = ConstraintSystem(space=space)
    ctrl = OnlineAdaptiveController(
        space=space,
        constraint_system=cs,
        learner_config=OnlineLearnerConfig(
            n_dims=16,
            k_dims=4,
            min_samples_for_rule_synthesis=16,
            risk_threshold=0.65,
            cooldown_updates=10,
        ),
    )

    # Phase 1: Unsafe activity focused on dimensions (0, 1, 2, 3), safe on (8, 9, 10, 11)
    for i in range(40):
        if i % 2 == 0:
            vec = [0.9, 0.9, 0.9, 0.9] + [0.0] * 12
            cfg = space.get_config((0, 1, 2, 3))
            safe = False
        else:
            vec = [0.0] * 8 + [0.9, 0.9, 0.9, 0.9] + [0.0] * 4
            cfg = space.get_config((8, 9, 10, 11))
            safe = True
        ctrl.observe_and_adapt(ValidationFeedback(decision_vector=vec, config=cfg, is_safe=safe))

    assert "learned_dim_risk_exclusion" in cs.constraints
    assert cs.check_config(space.get_config((0, 1, 2, 3))).failed
    assert not cs.check_config(space.get_config((8, 9, 10, 11))).failed

    # Cooldown check: immediate synthesize_rules() within cooldown does not oscillate
    audit_len_before = len(ctrl.learner.get_audit_chain())
    ctrl.learner.synthesize_rules()
    assert len(ctrl.learner.get_audit_chain()) == audit_len_before

    # Phase 2: Rehabilitate dimensions (0, 1, 2, 3) with many safe samples so posterior drops below 0.55
    for _ in range(80):
        vec = [0.9, 0.9, 0.9, 0.9] + [0.0] * 12
        cfg = space.get_config((0, 1, 2, 3))
        ctrl.observe_and_adapt(ValidationFeedback(decision_vector=vec, config=cfg, is_safe=True))

    assert "learned_dim_risk_exclusion" not in cs.constraints
    assert any(e["event_type"] == "rule_pruned" for e in ctrl.learner.get_audit_chain())


# ---------------------------------------------------------------------------
# Bounded Memory over 5,000+ Updates
# ---------------------------------------------------------------------------

def test_bounded_memory_over_5000_updates() -> None:
    history_cap = 200
    learner = OnlineConstraintLearner(
        OnlineLearnerConfig(
            n_dims=16,
            k_dims=4,
            history_maxlen=history_cap,
            min_samples_for_rule_synthesis=20,
            cooldown_updates=25,
        )
    )
    rng = np.random.default_rng(99)

    tracemalloc.start()
    mem_at_1000 = None
    for step in range(5500):
        is_safe = (step % 3 != 0)
        vec = rng.normal(0.0 if is_safe else 0.6, 0.3, size=16).tolist()
        cfg = ClConfig(tuple(sorted(int(x) for x in rng.choice(16, size=4, replace=False))))
        learner.update(ValidationFeedback(decision_vector=vec, config=cfg, is_safe=is_safe))
        if step % 50 == 0:
            learner.synthesize_rules()
        if step == 1000:
            mem_at_1000, _ = tracemalloc.get_traced_memory()

    mem_at_end, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert learner.step_count == 5500
    assert len(learner._recent_outcomes) <= history_cap
    assert len(learner.get_audit_chain()) <= history_cap
    assert learner.weights.shape == (16,)
    assert learner.verify_audit_chain() is True
    assert mem_at_1000 is not None
    # Growth between step 1,000 and step 5,500 must be strictly bounded (< 2 MB)
    assert (mem_at_end - mem_at_1000) < 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# Tamper-Evident Audit Chain & Persistence
# ---------------------------------------------------------------------------

def test_save_load_state_and_tamper_detection(tmp_path: Path) -> None:
    learner = OnlineConstraintLearner(OnlineLearnerConfig(n_dims=16, k_dims=4))
    w_true = np.array([1.0] * 4 + [0.0] * 8 + [-1.0] * 4, dtype=np.float64)
    for fb in _generate_linear_stream(16, 60, seed=55, w_true=w_true):
        learner.update(fb)
    learner.synthesize_rules()
    assert learner.verify_audit_chain() is True

    state_file = tmp_path / "learner_state.json"
    learner.save_state(str(state_file))

    loaded = OnlineConstraintLearner.load_state(str(state_file))
    assert loaded.step_count == learner.step_count
    assert np.allclose(loaded.weights, learner.weights)
    assert math.isclose(loaded.bias, learner.bias, rel_tol=1e-12)
    assert loaded.verify_audit_chain() is True

    probe = [0.7, -0.3] * 8
    assert loaded.predict_threat_probability(probe) == pytest.approx(
        learner.predict_threat_probability(probe), abs=1e-12
    )

    # 1) Single-byte modification in serialized JSON must fail closed
    raw_bytes = state_file.read_bytes()
    idx = raw_bytes.index(b"step_count")
    tampered = bytearray(raw_bytes)
    # Flip a byte inside the integrity digest at the end or inside a number
    digest_key_idx = raw_bytes.index(b"integrity_sha256")
    flip_pos = digest_key_idx + 25
    tampered[flip_pos] = ord("0") if tampered[flip_pos] != ord("0") else ord("1")
    tampered_path = tmp_path / "tampered_digest.json"
    tampered_path.write_bytes(bytes(tampered))
    with pytest.raises(ValueError, match="integrity|parse|Invalid"):
        OnlineConstraintLearner.load_state(str(tampered_path))

    # 2) Payload mutation without updating digest must fail closed
    data = json.loads(raw_bytes.decode("utf-8"))
    data["payload"]["bias"] = float(data["payload"]["bias"]) + 1.0
    tampered_payload_path = tmp_path / "tampered_payload.json"
    tampered_payload_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        OnlineConstraintLearner.load_state(str(tampered_payload_path))

    # 3) Corrupted audit chain entry even with matching outer digest must fail verify_audit_chain()
    if data["payload"]["audit_chain"]:
        data_bad_chain = json.loads(raw_bytes.decode("utf-8"))
        data_bad_chain["payload"]["audit_chain"][0]["event_type"] = "tampered_event"
        canonical = json.dumps(
            data_bad_chain["payload"], sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        import hashlib
        data_bad_chain["integrity_sha256"] = hashlib.sha256(canonical).hexdigest()
        bad_chain_path = tmp_path / "tampered_chain.json"
        bad_chain_path.write_text(json.dumps(data_bad_chain), encoding="utf-8")
        with pytest.raises(ValueError, match="audit chain"):
            OnlineConstraintLearner.load_state(str(bad_chain_path))


# ---------------------------------------------------------------------------
# End-to-End Controller Integration with ClSpace, ConstraintSystem, HyperValidator
# ---------------------------------------------------------------------------

def test_online_adaptive_controller_end_to_end_with_hypervalidator() -> None:
    space = ClSpace(n=16, k=4)
    cs = ConstraintSystem(space=space)
    adm = AdaptiveConstraintManager(space=space, constraint_system=cs)
    validator = HyperValidator(space=space, constraints=cs)

    ctrl = OnlineAdaptiveController(
        space=space,
        constraint_system=cs,
        adaptive_manager=adm,
        learner_config=OnlineLearnerConfig(
            n_dims=16, k_dims=4, min_samples_for_rule_synthesis=16, cooldown_updates=5
        ),
    )

    # First drive threat level down to LOW, then up to HIGH/CRITICAL, verifying core constraints remain
    for i in range(25):
        vec = [0.0] * 8 + [0.9, 0.85, 0.8, 0.75] + [0.0] * 4
        res = ctrl.observe_and_adapt(
            ValidationFeedback(decision_vector=vec, is_safe=True, threat_score=0.05)
        )
        assert res["accepted"] is True

    assert adm.get_threat_level() in (ThreatLevel.LOW, ThreatLevel.MEDIUM)
    assert "sorted_order" in cs.constraints
    assert "min_spread" in cs.constraints

    # Now stream adversarial attacks concentrated on dims (0, 1, 2, 3)
    for i in range(30):
        vec = [0.95, 0.90, 0.85, 0.80] + [0.05] * 12
        res = ctrl.observe_and_adapt(
            ValidationFeedback(decision_vector=vec, is_safe=False, threat_score=0.95)
        )
        assert res["accepted"] is True

    assert adm.get_threat_level() in (ThreatLevel.HIGH, ThreatLevel.CRITICAL)
    assert "sorted_order" in cs.constraints
    assert "unique_dimensions" in cs.constraints

    # HyperValidator now blocks the learned adversarial vector while permitting safe vector
    unsafe_req = ValidationRequest(
        agent_id="attacker", decision_vector=[0.95, 0.90, 0.85, 0.80] + [0.05] * 12
    )
    safe_req = ValidationRequest(
        agent_id="benign", decision_vector=[0.0] * 8 + [0.9, 0.85, 0.8, 0.75] + [0.0] * 4
    )
    assert validator.validate(unsafe_req).is_valid is False
    assert validator.validate(safe_req).is_valid is True


# ---------------------------------------------------------------------------
# Regression Tests for Numerical Overflow & Persisted State Bounds/NaN
# ---------------------------------------------------------------------------

def test_large_magnitude_vectors_no_overflow_or_warning() -> None:
    import warnings

    learner = OnlineConstraintLearner(OnlineLearnerConfig(n_dims=16, k_dims=4, learning_rate=0.2))
    max_feat_norm = math.sqrt(16.0)

    for scale in (1e200, 1e308):
        pos_unsafe = [scale, 0.0, -scale] + [0.0] * 13
        neg_safe = [-scale, 0.0, scale] + [0.0] * 13

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)
            v_pos = learner._normalize_features(np.array(pos_unsafe, dtype=np.float64))
            v_neg = learner._normalize_features(np.array(neg_safe, dtype=np.float64))

            assert np.all(np.isfinite(v_pos))
            assert np.all(np.isfinite(v_neg))
            assert float(np.linalg.norm(v_pos)) == pytest.approx(max_feat_norm, rel=1e-12)
            assert float(np.linalg.norm(v_neg)) == pytest.approx(max_feat_norm, rel=1e-12)
            expected_dir = np.array([1.0, 0.0, -1.0] + [0.0] * 13) / math.sqrt(2.0) * max_feat_norm
            assert np.allclose(v_pos, expected_dir, rtol=1e-12)
            assert np.allclose(v_neg, -expected_dir, rtol=1e-12)

            for _ in range(10):
                res_u = learner.update(ValidationFeedback(decision_vector=pos_unsafe, is_safe=False))
                res_s = learner.update(ValidationFeedback(decision_vector=neg_safe, is_safe=True))
                assert res_u["accepted"] is True
                assert res_s["accepted"] is True

            p_unsafe = learner.predict_threat_probability(pos_unsafe)
            p_safe = learner.predict_threat_probability(neg_safe)

        runtime_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        assert not runtime_warnings, f"Unexpected RuntimeWarnings: {runtime_warnings}"
        assert math.isfinite(p_unsafe) and math.isfinite(p_safe)
        assert p_unsafe > 0.75
        assert p_safe < 0.25
        assert p_unsafe > p_safe + 0.5

    ref_unsafe = [1e100, 0.0, -1e100] + [0.0] * 13
    ref_safe = [-1e100, 0.0, 1e100] + [0.0] * 13
    p_ref_unsafe = learner.predict_threat_probability(ref_unsafe)
    p_ref_safe = learner.predict_threat_probability(ref_safe)
    for scale in (1e200, 1e308):
        assert learner.predict_threat_probability([scale, 0.0, -scale] + [0.0] * 13) == pytest.approx(
            p_ref_unsafe, rel=1e-12
        )
        assert learner.predict_threat_probability([-scale, 0.0, scale] + [0.0] * 13) == pytest.approx(
            p_ref_safe, rel=1e-12
        )


def test_load_state_rejects_nan_json_and_invalid_bounds(tmp_path: Path) -> None:
    import hashlib

    learner = OnlineConstraintLearner(OnlineLearnerConfig(n_dims=16, k_dims=4))
    learner.update(
        ValidationFeedback(
            decision_vector=[0.5] * 16,
            config=ClConfig((0, 1, 2, 3)),
            is_safe=False,
        )
    )
    state_file = tmp_path / "base_state.json"
    learner.save_state(str(state_file))
    base_data = json.loads(state_file.read_text(encoding="utf-8"))

    def _write_resigned(payload_obj: Dict[str, Any], filename: str) -> Path:
        canonical = json.dumps(payload_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
        envelope = {
            "version": "1.0.0",
            "payload": payload_obj,
            "integrity_sha256": hashlib.sha256(canonical).hexdigest(),
        }
        p = tmp_path / filename
        p.write_text(json.dumps(envelope), encoding="utf-8")
        return p

    # 1) Raw JSON NaN/Infinity tokens in recent_outcomes
    for bad_const in (float("nan"), float("inf"), float("-inf")):
        nan_payload = json.loads(json.dumps(base_data["payload"]))
        nan_payload["recent_outcomes"] = [[bad_const, 0.5]]
        raw_nan_path = _write_resigned(nan_payload, f"raw_const_{abs(hash(str(bad_const)))}.json")
        with pytest.raises(ValueError, match="Non-standard JSON constant|Non-finite"):
            OnlineConstraintLearner.load_state(str(raw_nan_path))

    # 2) Out-of-bounds recent_outcomes [2.0, 0.5] and bool [True, 0.5] with valid SHA-256
    for bad_outcome, fname in (
        ([[2.0, 0.5]], "oob_outcome.json"),
        ([[True, 0.5]], "bool_outcome.json"),
        ([[0.0, -0.1]], "neg_prob_outcome.json"),
    ):
        p_obj = json.loads(json.dumps(base_data["payload"]))
        p_obj["recent_outcomes"] = bad_outcome
        bad_path = _write_resigned(p_obj, fname)
        with pytest.raises(ValueError, match="recent_outcomes"):
            OnlineConstraintLearner.load_state(str(bad_path))

    # 3) Negative, bool, or inconsistent dim_total / dim_unsafe with valid SHA-256
    bad_dim_cases = [
        ([-1] + [0] * 15, [0] * 16, "neg_dim_total.json"),
        ([True] + [0] * 15, [0] * 16, "bool_dim_total.json"),
        ([1] * 16, [True] + [0] * 15, "bool_dim_unsafe.json"),
        ([1] * 16, [2] + [0] * 15, "unsafe_gt_total.json"),
    ]
    for d_tot, d_uns, fname in bad_dim_cases:
        p_obj = json.loads(json.dumps(base_data["payload"]))
        p_obj["dim_total"] = d_tot
        p_obj["dim_unsafe"] = d_uns
        bad_path = _write_resigned(p_obj, fname)
        with pytest.raises(ValueError, match="dimension count"):
            OnlineConstraintLearner.load_state(str(bad_path))
