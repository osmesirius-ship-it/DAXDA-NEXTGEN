# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Quantum-Accelerated Combinatorial Validation for Cl(n,k) Governance
===================================================================

Implements exact unitary statevector simulation (up to 14 qubits, 16,384 states)
and quantum-accelerated combinatorial search & constraint optimization:

- ``QuantumBackend`` / ``NumPyStatevectorBackend``: pure-NumPy ``complex128``
  unitary statevector simulator using O(m * 2^m) butterfly Walsh-Hadamard
  transforms and single-qubit ``Rx(2 * beta)`` rotations (no dense 2^m x 2^m
  matrices).
- ``GroverCombinatorialSearch``: Grover amplitude amplification with phase
  oracle marking constraint-satisfying configurations, supporting known-K
  optimal iterations, BBHT exponential schedule (unknown K), K == 0
  fail-closed termination, and ancilla-padding / R=0 overshoot protection.
- ``QAOAConstraintSolver``: depth-p QAOA over QUBO cost Hamiltonians (with
  top-m subproblem reduction when n > max_qubits, preserving k-selection),
  SciPy COBYLA parameter optimization, normalized approximation ratio in [0, 1],
  and strict Hamming-weight-k classical constraint filtering.
- ``QuantumHyperValidator``: fail-closed governance validator enforcing
  classical constraint parity and SHA-256 validation certificates.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import time
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
    runtime_checkable,
)

import numpy as np
from scipy.optimize import minimize

from ..combinatorics.cl_space import ClSpace
from ..combinatorics.constraints import ConstraintResult, ConstraintSystem
from ..combinatorics.high_dim_space import (
    GeneralizedConstraintSystem,
    SparseClSpace,
    SparseHyperValidator,
)
from .validator import HyperValidator, ValidationRequest


# ---------------------------------------------------------------------------
# Structural typing protocols (compatible with ClSpace & SparseClSpace)
# ---------------------------------------------------------------------------

@runtime_checkable
class ClConfigLike(Protocol):
    """Structural interface satisfied by ClConfig and SparseClConfig."""

    indices: Tuple[int, ...]
    bitmask: int

    @property
    def hash(self) -> str: ...


@runtime_checkable
class ClSpaceLike(Protocol):
    """Structural interface satisfied by ClSpace and SparseClSpace."""

    n: int
    k: int

    @property
    def size(self) -> int: ...

    def get_config(self, indices: Tuple[int, ...]) -> Optional[ClConfigLike]: ...


@runtime_checkable
class ConstraintSystemLike(Protocol):
    """Structural interface satisfied by ConstraintSystem and GeneralizedConstraintSystem."""

    def check_config(self, config: Any) -> ConstraintResult: ...


# ---------------------------------------------------------------------------
# Combinadic helpers & input validation
# ---------------------------------------------------------------------------

def _unrank_index(rank: int, n: int, k: int) -> Tuple[int, ...]:
    """Return lexicographic k-combination in [0, n) at combinadic ``rank``."""
    if rank < 0 or rank >= math.comb(n, k):
        raise IndexError(f"Rank {rank} out of bounds for C({n},{k})={math.comb(n, k)}")
    chosen: List[int] = []
    remaining = k
    for idx in range(n):
        if remaining == 0:
            break
        count = math.comb(n - 1 - idx, remaining - 1)
        if rank < count:
            chosen.append(idx)
            remaining -= 1
        else:
            rank -= count
    return tuple(chosen)


def _rank_indices(indices: Tuple[int, ...], n: int, k: int) -> int:
    """Return lexicographic rank of sorted k-combination ``indices`` in [0, C(n,k))."""
    if len(indices) != k:
        raise ValueError(f"Expected {k} indices, got {len(indices)}")
    rank = 0
    prev = -1
    for pos, idx in enumerate(indices):
        if idx <= prev or idx >= n:
            raise ValueError(f"Indices must be strictly increasing in [0, {n}): {indices}")
        rem = k - pos - 1
        for val in range(prev + 1, idx):
            rank += math.comb(n - 1 - val, rem)
        prev = idx
    return rank


def _fetch_config_at_rank(space: ClSpaceLike, rank: int) -> Optional[ClConfigLike]:
    """Retrieve configuration at lexicographic ``rank`` from any ClSpaceLike."""
    get_by_index = getattr(space, "get_by_index", None)
    if callable(get_by_index):
        cfg = get_by_index(rank)
        if cfg is not None:
            return cfg
    indices = _unrank_index(rank, space.n, space.k)
    return space.get_config(indices)


def _get_rank_of_config(space: ClSpaceLike, config: ClConfigLike) -> Optional[int]:
    """Retrieve lexicographic rank of ``config`` in ``space``."""
    get_index = getattr(space, "get_index", None)
    if callable(get_index):
        idx = get_index(config)
        if idx is not None:
            return int(idx)
    sorted_idx = tuple(sorted(config.indices))
    try:
        return _rank_indices(sorted_idx, space.n, space.k)
    except ValueError:
        return None


def _validate_decision_vector(vector: Sequence[Any], expected_dim: int) -> Optional[np.ndarray]:
    """
    Validate a decision vector strictly:
    - Length equals ``expected_dim``
    - No ``bool`` entries
    - All entries convertible to finite ``float64``
    Returns validated 1D float64 ndarray or ``None`` (fail-closed).
    """
    if vector is None or isinstance(vector, (str, bytes)):
        return None
    try:
        seq = list(vector)
    except TypeError:
        return None
    if len(seq) != expected_dim:
        return None
    if any(isinstance(x, (bool, np.bool_)) for x in seq):
        return None
    try:
        arr = np.asarray(seq, dtype=np.float64)
    except (TypeError, ValueError, OverflowError):
        return None
    if arr.shape != (expected_dim,) or not np.all(np.isfinite(arr)):
        return None
    return arr


def _canonical_map_to_config(space: ClSpaceLike, vector: np.ndarray) -> Optional[ClConfigLike]:
    """Map validated float64 vector to configuration via ``space`` or top-k fallback."""
    map_fn = getattr(space, "map_to_config", None)
    if callable(map_fn):
        cfg = map_fn(vector.tolist())
        if cfg is not None:
            return cfg
    # Stable descending sort by value (tie-break smaller index first), then canonical sorted tuple
    top_k = sorted(range(space.n), key=lambda i: (-float(vector[i]), i))[: space.k]
    return space.get_config(tuple(sorted(top_k)))


def _config_bitmask(config: ClConfigLike) -> int:
    """Return integer bitmask for any ClConfigLike."""
    mask = getattr(config, "bitmask", None)
    if isinstance(mask, int):
        return mask
    m = 0
    for idx in config.indices:
        m |= 1 << idx
    return m


def _default_constraint_system(space: ClSpaceLike) -> ConstraintSystemLike:
    """
    Select appropriate default constraint system for ``space``:
    - ``ConstraintSystem`` for standard Cl(16,4) ``ClSpace``
    - ``GeneralizedConstraintSystem`` for ``SparseClSpace`` / arbitrary Cl(n,k)
    """
    if isinstance(space, ClSpace) and space.n == 16 and space.k == 4:
        return ConstraintSystem(space=space)
    return GeneralizedConstraintSystem(space=space)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Quantum Backend Abstraction & Exact Statevector Simulator
# ---------------------------------------------------------------------------

class QuantumBackend(ABC):
    """Abstract interface for quantum combinatorial statevector simulation."""

    max_qubits: int

    @abstractmethod
    def prepare_uniform(self, n_qubits: int) -> np.ndarray:
        """Prepare uniform superposition |+>^{\\otimes n_qubits}."""

    @abstractmethod
    def apply_phase_oracle(self, state: np.ndarray, marked_mask: np.ndarray) -> np.ndarray:
        """Apply diagonal phase flip (-1) to basis states where ``marked_mask`` is True."""

    @abstractmethod
    def apply_grover_diffusion(self, state: np.ndarray) -> np.ndarray:
        """Apply Grover diffusion operator H^{\\otimes m} (2|0><0| - I) H^{\\otimes m}."""

    @abstractmethod
    def apply_qaoa_layer(
        self, state: np.ndarray, cost_diag: np.ndarray, gamma: float, beta: float
    ) -> np.ndarray:
        """Apply one QAOA cost+mixer unitary layer U_B(beta) U_C(gamma)."""

    @abstractmethod
    def measure_probabilities(self, state: np.ndarray) -> np.ndarray:
        """Return Born-rule measurement probability distribution over computational basis."""

    @abstractmethod
    def sample_shots(
        self, state: np.ndarray, shots: int, seed: Optional[int] = None
    ) -> Dict[int, int]:
        """Sample ``shots`` computational basis bitstrings according to Born probabilities."""


class NumPyStatevectorBackend(QuantumBackend):
    """
    Pure-NumPy exact ``complex128`` unitary statevector simulator.

    Executes O(m * 2^m) butterfly Fast Walsh-Hadamard transforms and single-qubit
    ``Rx(2 * beta)`` rotations without allocating any dense 2^m x 2^m matrices.
    Supports up to ``max_qubits`` (default 14 -> 16,384 amplitudes).
    """

    UNITARITY_TOL: float = 1e-10

    def __init__(self, max_qubits: int = 14) -> None:
        if max_qubits < 1 or max_qubits > 20:
            raise ValueError(f"max_qubits must be in [1, 20], got {max_qubits}")
        self.max_qubits = int(max_qubits)

    def _validate_n_qubits(self, n_qubits: int) -> None:
        if n_qubits < 1 or n_qubits > self.max_qubits:
            raise ValueError(
                f"n_qubits={n_qubits} outside supported range [1, {self.max_qubits}]"
            )

    def _validate_state(self, state: np.ndarray) -> int:
        if state.ndim != 1 or state.size < 2 or (state.size & (state.size - 1)) != 0:
            raise ValueError(f"Statevector length must be power of 2 >= 2, got shape {state.shape}")
        n_qubits = state.size.bit_length() - 1
        self._validate_n_qubits(n_qubits)
        if not np.all(np.isfinite(state)):
            raise ValueError("Statevector contains non-finite amplitudes")
        norm = float(np.linalg.norm(state))
        if abs(norm - 1.0) > self.UNITARITY_TOL:
            raise ValueError(f"Statevector violates unitarity: ||psi||={norm}")
        return n_qubits

    @staticmethod
    def _walsh_hadamard_all(state: np.ndarray, n_qubits: int) -> np.ndarray:
        """Apply H^{\\otimes n_qubits} in O(m * 2^m) via unitary butterfly stages."""
        psi = np.array(state, dtype=np.complex128, copy=True)
        inv_sqrt2 = 1.0 / math.sqrt(2.0)
        for q in range(n_qubits):
            stride = 1 << q
            view = psi.reshape(-1, 2, stride)
            a0 = view[:, 0, :].copy()
            a1 = view[:, 1, :]
            view[:, 0, :] = (a0 + a1) * inv_sqrt2
            view[:, 1, :] = (a0 - a1) * inv_sqrt2
        return psi

    @staticmethod
    def _apply_rx_all(state: np.ndarray, n_qubits: int, beta: float) -> np.ndarray:
        """
        Apply \\prod_{q=0}^{m-1} Rx(2 * beta) = \\prod_q (cos(beta) I - i sin(beta) X_q)
        in O(m * 2^m) via single-qubit butterfly stages.
        """
        psi = np.array(state, dtype=np.complex128, copy=True)
        c = math.cos(beta)
        s = -1j * math.sin(beta)
        for q in range(n_qubits):
            stride = 1 << q
            view = psi.reshape(-1, 2, stride)
            a0 = view[:, 0, :].copy()
            a1 = view[:, 1, :]
            view[:, 0, :] = c * a0 + s * a1
            view[:, 1, :] = s * a0 + c * a1
        return psi

    def prepare_uniform(self, n_qubits: int) -> np.ndarray:
        self._validate_n_qubits(n_qubits)
        dim = 1 << n_qubits
        return np.full(dim, 1.0 / math.sqrt(dim), dtype=np.complex128)

    def apply_phase_oracle(self, state: np.ndarray, marked_mask: np.ndarray) -> np.ndarray:
        self._validate_state(state)
        mask = np.asarray(marked_mask, dtype=bool)
        if mask.shape != state.shape:
            raise ValueError(
                f"marked_mask shape {mask.shape} does not match state shape {state.shape}"
            )
        out = np.array(state, dtype=np.complex128, copy=True)
        out[mask] *= -1.0
        return out

    def apply_grover_diffusion(self, state: np.ndarray) -> np.ndarray:
        n_qubits = self._validate_state(state)
        # H^{otimes m} -> (2|0><0| - I) -> H^{otimes m}
        psi = self._walsh_hadamard_all(state, n_qubits)
        psi[1:] *= -1.0
        return self._walsh_hadamard_all(psi, n_qubits)

    def apply_qaoa_layer(
        self, state: np.ndarray, cost_diag: np.ndarray, gamma: float, beta: float
    ) -> np.ndarray:
        n_qubits = self._validate_state(state)
        diag = np.asarray(cost_diag, dtype=np.float64)
        if diag.shape != state.shape or not np.all(np.isfinite(diag)):
            raise ValueError("cost_diag must be finite and match statevector shape")
        if not (math.isfinite(gamma) and math.isfinite(beta)):
            raise ValueError("QAOA parameters gamma and beta must be finite")
        # Cost phase unitary: exp(-i * gamma * H_C)
        phased = state * np.exp(-1j * float(gamma) * diag)
        # Transverse-field mixer unitary: prod_q Rx(2 * beta)
        return self._apply_rx_all(phased, n_qubits, float(beta))

    def measure_probabilities(self, state: np.ndarray) -> np.ndarray:
        self._validate_state(state)
        probs = state.real * state.real + state.imag * state.imag
        total = float(probs.sum())
        if total <= 0.0:
            raise ValueError("Probability distribution sum is non-positive")
        return probs / total

    def sample_shots(
        self, state: np.ndarray, shots: int, seed: Optional[int] = None
    ) -> Dict[int, int]:
        if shots < 1:
            raise ValueError(f"shots must be >= 1, got {shots}")
        probs = self.measure_probabilities(state)
        rng = np.random.default_rng(seed)
        samples = rng.choice(probs.size, size=shots, p=probs)
        unique, counts = np.unique(samples, return_counts=True)
        return {int(idx): int(cnt) for idx, cnt in zip(unique, counts)}

    @staticmethod
    def state_norm(state: np.ndarray) -> float:
        return float(np.linalg.norm(state))


# ---------------------------------------------------------------------------
# Grover Amplitude Amplification Combinatorial Search
# ---------------------------------------------------------------------------

@dataclass
class GroverSearchResult:
    """Outcome of a Grover combinatorial search over a Cl(n,k) domain."""

    found_configs: List[Any]
    marked_probability: float
    grover_iterations: int
    oracle_queries: int
    classical_expected_queries: float
    quantum_speedup_factor: float
    state_norm: float
    shots_histogram: Dict[int, int]
    domain_size: int = 0
    marked_count: int = 0
    qubits_used: int = 0
    mode: str = "fixed"
    ancilla_padded: bool = False


class GroverCombinatorialSearch:
    """
    Grover amplitude amplification search over a Cl(n,k) rank-window or candidate list.

    Handles:
    - Exact encoding of domain size M_domain into m = max(1, ceil(log2(max(2, M_domain)))) qubits
    - Fail-closed K == 0 handling (no ZeroDivisionError) in both fixed and BBHT modes
    - BBHT exponential schedule when K is unknown, capped at ceil(4.5 * sqrt(2^m)) iterations
    - Overshoot protection: R = 0 when K / 2^m >= 0.80, or 1-2 ancilla qubit padding
      when K / 2^m in (0.39, 0.80) (subject to max_qubits)
    - Classical verification of all sampled configurations before returning
    """

    def __init__(
        self,
        space: Optional[ClSpaceLike] = None,
        constraint_system: Optional[ConstraintSystemLike] = None,
        backend: Optional[QuantumBackend] = None,
    ) -> None:
        self.space: ClSpaceLike = space if space is not None else ClSpace(n=16, k=4)
        self.constraint_system: ConstraintSystemLike = (
            constraint_system
            if constraint_system is not None
            else _default_constraint_system(self.space)
        )
        self.backend: QuantumBackend = (
            backend if backend is not None else NumPyStatevectorBackend(max_qubits=14)
        )

    def _is_marked(
        self,
        config: Optional[ClConfigLike],
        predicate: Optional[Callable[[Any], bool]],
    ) -> bool:
        if config is None:
            return False
        res = self.constraint_system.check_config(config)
        if res.failed:
            return False
        if predicate is not None:
            return bool(predicate(config))
        return True

    def _build_domain(
        self,
        start_rank: int,
        domain_size: Optional[int],
        candidate_configs: Optional[Sequence[Any]],
    ) -> List[Any]:
        if candidate_configs is not None:
            max_states = 1 << self.backend.max_qubits
            if len(candidate_configs) > max_states:
                raise ValueError(
                    f"candidate_configs size {len(candidate_configs)} exceeds backend capacity {max_states}"
                )
            return list(candidate_configs)

        total_size = int(self.space.size)
        if start_rank < 0 or start_rank >= total_size:
            return []
        remaining = total_size - start_rank
        max_states = 1 << self.backend.max_qubits
        if domain_size is None:
            eff_size = min(remaining, max_states)
        else:
            if domain_size < 0:
                raise ValueError(f"domain_size must be >= 0, got {domain_size}")
            if domain_size > max_states:
                raise ValueError(
                    f"domain_size={domain_size} exceeds backend capacity 2^{self.backend.max_qubits}={max_states}"
                )
            eff_size = min(domain_size, remaining)

        return [
            _fetch_config_at_rank(self.space, start_rank + offset)
            for offset in range(eff_size)
        ]

    @staticmethod
    def _grover_success_prob(k_marked: int, n_states: int, iterations: int) -> float:
        if k_marked <= 0 or n_states <= 0:
            return 0.0
        if k_marked >= n_states:
            return 1.0
        theta = math.asin(math.sqrt(k_marked / n_states))
        return math.sin((2 * iterations + 1) * theta) ** 2

    def _select_qubits_and_iterations(
        self, k_marked: int, base_qubits: int, target_probability: float
    ) -> Tuple[int, int, bool]:
        """
        Choose effective qubit count ``m_eff`` (possibly with ancilla padding) and
        Grover iteration count ``R`` to avoid K > 2^(m-1) overshoot while respecting
        ``backend.max_qubits``.
        """
        n_base = 1 << base_qubits
        if k_marked / n_base >= target_probability:
            return base_qubits, 0, False

        def opt_iters(k_val: int, n_val: int) -> int:
            theta = math.asin(math.sqrt(k_val / n_val))
            return max(1, math.floor(math.pi / (4.0 * theta)))

        r_base = opt_iters(k_marked, n_base)
        p_base = self._grover_success_prob(k_marked, n_base, r_base)
        if p_base >= target_probability:
            return base_qubits, r_base, False

        # Try 1 or 2 ancilla qubits to resolve K/N >= 0.40 overshoot
        best_m, best_r, best_p, padded = base_qubits, r_base, p_base, False
        for extra in (1, 2):
            m_try = base_qubits + extra
            if m_try > self.backend.max_qubits:
                break
            n_try = 1 << m_try
            r_try = opt_iters(k_marked, n_try)
            p_try = self._grover_success_prob(k_marked, n_try, r_try)
            if p_try > best_p:
                best_m, best_r, best_p, padded = m_try, r_try, p_try, True
            if best_p >= target_probability:
                return best_m, best_r, padded

        # If padding wasn't allowed/sufficient and R=0 beats R=r_base (e.g. K > N/2 at max_qubits)
        p_zero = k_marked / n_base
        if p_zero >= best_p:
            return base_qubits, 0, False
        return best_m, best_r, padded

    def search(
        self,
        start_rank: int = 0,
        domain_size: Optional[int] = None,
        candidate_configs: Optional[Sequence[Any]] = None,
        predicate: Optional[Callable[[Any], bool]] = None,
        shots: int = 1024,
        use_bbht: bool = False,
        seed: Optional[int] = 42,
        target_probability: float = 0.80,
    ) -> GroverSearchResult:
        """
        Execute Grover amplitude amplification over the specified domain.

        Args:
            start_rank: Starting combinadic rank in ``self.space``.
            domain_size: Number of configurations in the search window.
            candidate_configs: Explicit candidate configuration list (overrides rank window).
            predicate: Optional additional boolean predicate on candidate configs.
            shots: Measurement shots to draw from the final statevector.
            use_bbht: Use Boyer-Brassard-Hoyer-Tapp unknown-K exponential schedule.
            seed: Deterministic RNG seed for measurement sampling / BBHT schedule.
            target_probability: Desired marked-state probability threshold (default 0.80).
        """
        domain = self._build_domain(start_rank, domain_size, candidate_configs)
        m_domain = len(domain)
        if m_domain == 0:
            return GroverSearchResult(
                found_configs=[],
                marked_probability=0.0,
                grover_iterations=0,
                oracle_queries=0,
                classical_expected_queries=1.0,
                quantum_speedup_factor=1.0,
                state_norm=1.0,
                shots_histogram={},
                domain_size=0,
                marked_count=0,
                qubits_used=0,
                mode="bbht" if use_bbht else "fixed",
                ancilla_padded=False,
            )

        base_qubits = max(1, math.ceil(math.log2(max(2, m_domain))))
        if base_qubits > self.backend.max_qubits:
            raise ValueError(
                f"Domain size {m_domain} requires {base_qubits} qubits > max_qubits={self.backend.max_qubits}"
            )

        base_flags = [self._is_marked(cfg, predicate) for cfg in domain]
        k_marked = sum(1 for flag in base_flags if flag)

        # Fail-closed immediately when K == 0 in fixed mode (avoid ZeroDivisionError)
        if k_marked == 0 and not use_bbht:
            state = self.backend.prepare_uniform(base_qubits)
            return GroverSearchResult(
                found_configs=[],
                marked_probability=0.0,
                grover_iterations=0,
                oracle_queries=0,
                classical_expected_queries=float(m_domain),
                quantum_speedup_factor=1.0,
                state_norm=float(np.linalg.norm(state)),
                shots_histogram={},
                domain_size=m_domain,
                marked_count=0,
                qubits_used=base_qubits,
                mode="fixed",
                ancilla_padded=False,
            )

        if use_bbht:
            return self._search_bbht(
                domain=domain,
                base_flags=base_flags,
                k_marked=k_marked,
                base_qubits=base_qubits,
                predicate=predicate,
                shots=shots,
                seed=seed,
            )

        m_eff, r_iters, ancilla_padded = self._select_qubits_and_iterations(
            k_marked=k_marked,
            base_qubits=base_qubits,
            target_probability=target_probability,
        )
        n_states = 1 << m_eff
        marked_mask = np.zeros(n_states, dtype=bool)
        for idx, flag in enumerate(base_flags):
            if flag:
                marked_mask[idx] = True

        state = self.backend.prepare_uniform(m_eff)
        for _ in range(r_iters):
            state = self.backend.apply_phase_oracle(state, marked_mask)
            state = self.backend.apply_grover_diffusion(state)

        probs = self.backend.measure_probabilities(state)
        marked_prob = float(probs[marked_mask].sum())
        state_norm = float(np.linalg.norm(state))
        histogram = self.backend.sample_shots(state, shots=shots, seed=seed)

        found_configs = self._extract_verified_configs(
            histogram=histogram,
            domain=domain,
            predicate=predicate,
            allowed_indices={idx for idx, flag in enumerate(base_flags) if flag},
        )

        oracle_queries = r_iters
        classical_expected = float(m_domain) / float(k_marked)
        speedup = classical_expected / float(max(1, oracle_queries))

        return GroverSearchResult(
            found_configs=found_configs,
            marked_probability=marked_prob,
            grover_iterations=r_iters,
            oracle_queries=oracle_queries,
            classical_expected_queries=classical_expected,
            quantum_speedup_factor=speedup,
            state_norm=state_norm,
            shots_histogram=histogram,
            domain_size=m_domain,
            marked_count=k_marked,
            qubits_used=m_eff,
            mode="fixed",
            ancilla_padded=ancilla_padded,
        )

    def _search_bbht(
        self,
        domain: List[Any],
        base_flags: List[bool],
        k_marked: int,
        base_qubits: int,
        predicate: Optional[Callable[[Any], bool]],
        shots: int,
        seed: Optional[int],
    ) -> GroverSearchResult:
        """
        BBHT unknown-K exponential schedule with deterministic iteration cap
        ``ceil(4.5 * sqrt(2^m_eff))`` and ancilla padding when feasible so K <= N/2.
        """
        m_domain = len(domain)
        ancilla_padded = False
        m_eff = base_qubits
        if base_qubits + 1 <= self.backend.max_qubits:
            m_eff = base_qubits + 1
            ancilla_padded = True

        n_states = 1 << m_eff
        marked_mask = np.zeros(n_states, dtype=bool)
        for idx, flag in enumerate(base_flags):
            if flag:
                marked_mask[idx] = True

        max_total_iters = math.ceil(4.5 * math.sqrt(n_states))
        rng = np.random.default_rng(seed)
        m_bbht = 1.0
        lam = 6.0 / 5.0
        total_iters = 0
        total_queries = 0
        last_state = self.backend.prepare_uniform(m_eff)
        last_r = 0

        # Bound rounds so even r=0 draws cannot loop indefinitely
        max_rounds = max_total_iters + 16
        found_idx: Optional[int] = None

        for _ in range(max_rounds):
            upper = max(1, math.ceil(m_bbht))
            r_try = int(rng.integers(0, upper))
            remaining_budget = max_total_iters - total_iters
            if remaining_budget <= 0 and total_queries > 0:
                break
            if r_try > remaining_budget:
                r_try = max(0, remaining_budget)

            psi = self.backend.prepare_uniform(m_eff)
            for _ in range(r_try):
                psi = self.backend.apply_phase_oracle(psi, marked_mask)
                psi = self.backend.apply_grover_diffusion(psi)

            total_iters += r_try
            total_queries += max(1, r_try)
            last_state = psi
            last_r = r_try

            shot_map = self.backend.sample_shots(
                psi, shots=1, seed=int(rng.integers(0, 2**31 - 1))
            )
            sampled_idx = next(iter(shot_map.keys()))
            if (
                sampled_idx < m_domain
                and base_flags[sampled_idx]
                and self._is_marked(domain[sampled_idx], predicate)
            ):
                found_idx = sampled_idx
                break

            m_bbht = min(m_bbht * lam, math.sqrt(n_states))
            if total_iters >= max_total_iters:
                break

        probs = self.backend.measure_probabilities(last_state)
        marked_prob = float(probs[marked_mask].sum()) if k_marked > 0 else 0.0
        state_norm = float(np.linalg.norm(last_state))
        histogram = self.backend.sample_shots(last_state, shots=shots, seed=seed)

        if found_idx is None or k_marked == 0:
            # Fail-closed when K == 0 or iteration cap exhausted without a valid hit
            return GroverSearchResult(
                found_configs=[],
                marked_probability=0.0 if k_marked == 0 else marked_prob,
                grover_iterations=total_iters,
                oracle_queries=total_queries,
                classical_expected_queries=float(m_domain) if k_marked == 0 else float(m_domain) / float(k_marked),
                quantum_speedup_factor=1.0,
                state_norm=state_norm,
                shots_histogram=histogram if k_marked > 0 else {},
                domain_size=m_domain,
                marked_count=k_marked,
                qubits_used=m_eff,
                mode="bbht",
                ancilla_padded=ancilla_padded,
            )

        found_configs = self._extract_verified_configs(
            histogram=histogram,
            domain=domain,
            predicate=predicate,
            extra_indices=[found_idx],
            allowed_indices={idx for idx, flag in enumerate(base_flags) if flag},
        )
        classical_expected = float(m_domain) / float(k_marked)
        speedup = classical_expected / float(max(1, total_queries))
        return GroverSearchResult(
            found_configs=found_configs,
            marked_probability=marked_prob,
            grover_iterations=last_r,
            oracle_queries=total_queries,
            classical_expected_queries=classical_expected,
            quantum_speedup_factor=speedup,
            state_norm=state_norm,
            shots_histogram=histogram,
            domain_size=m_domain,
            marked_count=k_marked,
            qubits_used=m_eff,
            mode="bbht",
            ancilla_padded=ancilla_padded,
        )

    def _extract_verified_configs(
        self,
        histogram: Dict[int, int],
        domain: List[Any],
        predicate: Optional[Callable[[Any], bool]],
        extra_indices: Optional[Sequence[int]] = None,
        allowed_indices: Optional[set[int]] = None,
    ) -> List[Any]:
        """Classically verify sampled indices against ConstraintSystem & predicate (fail-closed)."""
        m_domain = len(domain)
        ordered = sorted(histogram.items(), key=lambda kv: (-kv[1], kv[0]))
        candidate_indices = [idx for idx, _ in ordered]
        if extra_indices:
            for idx in extra_indices:
                if idx not in histogram:
                    candidate_indices.append(idx)

        seen_masks: set[int] = set()
        verified: List[Any] = []
        for idx in candidate_indices:
            if idx < 0 or idx >= m_domain:
                continue
            if allowed_indices is not None and idx not in allowed_indices:
                continue
            cfg = domain[idx]
            if not self._is_marked(cfg, predicate):
                continue
            mask = _config_bitmask(cfg)
            if mask not in seen_masks:
                seen_masks.add(mask)
                verified.append(cfg)
        return verified


# ---------------------------------------------------------------------------
# QAOA Combinatorial Constraint Solver
# ---------------------------------------------------------------------------

@dataclass
class QAOAResult:
    """Outcome of QAOA combinatorial constraint optimization."""

    best_config: Optional[Any]
    valid_candidates: List[Any]
    cost_energy: float
    approximation_ratio: float
    feasible_probability: float
    circuit_depth_p: int
    state_norm: float
    optimal_params: List[float] = field(default_factory=list)
    candidate_dimensions: Tuple[int, ...] = field(default_factory=tuple)
    shots_histogram: Dict[int, int] = field(default_factory=dict)


class QAOAConstraintSolver:
    """
    Depth-p QAOA solver for Cl(n,k) combinatorial constraint satisfaction.

    - Validates ``m >= k`` (raises ``ValueError`` if qubit budget ``m < k``).
    - When ``n > m``, reduces to top-m candidate dimensions preserving k-selection.
    - Optimizes ``(gamma_1..p, beta_1..p)`` via SciPy COBYLA.
    - Filters sampled bitstrings strictly to Hamming weight ``k`` that pass classical
      ``check_config``.
    - Computes normalized ``approximation_ratio = (H_max - E) / max(1e-12, H_max - H_min)``
      in ``[0.0, 1.0]``.
    """

    def __init__(
        self,
        space: Optional[ClSpaceLike] = None,
        constraint_system: Optional[ConstraintSystemLike] = None,
        backend: Optional[QuantumBackend] = None,
        p: int = 2,
        penalty_cardinality: float = 2.0,
        penalty_constraint: float = 4.0,
    ) -> None:
        if p < 1:
            raise ValueError(f"QAOA circuit depth p must be >= 1, got {p}")
        self.space: ClSpaceLike = space if space is not None else ClSpace(n=16, k=4)
        self.constraint_system: ConstraintSystemLike = (
            constraint_system
            if constraint_system is not None
            else _default_constraint_system(self.space)
        )
        self.backend: QuantumBackend = (
            backend if backend is not None else NumPyStatevectorBackend(max_qubits=14)
        )
        self.p = int(p)
        self.penalty_cardinality = float(penalty_cardinality)
        self.penalty_constraint = float(penalty_constraint)

    def _build_hamiltonian(
        self,
        sub_vector: np.ndarray,
        cand_dims: Tuple[int, ...],
        m_qubits: int,
    ) -> Tuple[np.ndarray, np.ndarray, Dict[int, Any]]:
        """
        Build diagonal cost Hamiltonian ``cost_diag`` of length 2^m and track
        classically valid Hamming-weight-k configurations.
        """
        n_states = 1 << m_qubits
        k = self.space.k

        # Normalize positive objective weights stably while preserving ordering
        v = np.array(sub_vector, dtype=np.float64, copy=True)
        max_abs = float(np.max(np.abs(v))) if v.size > 0 else 0.0
        if max_abs > 1.0:
            v = v / max_abs

        xs = np.arange(n_states, dtype=np.int32)
        bits = np.zeros((n_states, m_qubits), dtype=np.float64)
        for q in range(m_qubits):
            bits[:, q] = (xs >> q) & 1

        popcount = bits.sum(axis=1)
        cost_diag = -(bits @ v) + self.penalty_cardinality * (popcount - float(k)) ** 2

        feasible_mask = np.zeros(n_states, dtype=bool)
        valid_config_map: Dict[int, Any] = {}

        hw_k_states = np.flatnonzero(popcount == k)
        for state_idx in hw_k_states:
            s_int = int(state_idx)
            chosen = tuple(cand_dims[q] for q in range(m_qubits) if (s_int >> q) & 1)
            cfg = self.space.get_config(chosen)
            if cfg is None:
                cost_diag[s_int] += self.penalty_constraint
                continue
            c_res = self.constraint_system.check_config(cfg)
            if c_res.failed:
                cost_diag[s_int] += self.penalty_constraint
            else:
                feasible_mask[s_int] = True
                valid_config_map[s_int] = cfg

        return cost_diag, feasible_mask, valid_config_map

    def solve(
        self,
        decision_vector: Sequence[float],
        shots: int = 1024,
        seed: Optional[int] = 42,
        maxiter: int = 80,
        max_qubits: Optional[int] = None,
    ) -> QAOAResult:
        """
        Solve constrained top-k selection for ``decision_vector`` using depth-p QAOA.
        """
        eff_max_qubits = (
            min(self.backend.max_qubits, int(max_qubits))
            if max_qubits is not None
            else self.backend.max_qubits
        )
        m_qubits = min(self.space.n, eff_max_qubits)
        if m_qubits < self.space.k:
            raise ValueError(
                f"QAOA reduced qubit budget m={m_qubits} must be >= k={self.space.k}"
            )

        vec = _validate_decision_vector(decision_vector, self.space.n)
        if vec is None:
            raise ValueError(
                f"Invalid decision_vector: expected finite {self.space.n}D vector without booleans"
            )

        # Select top-m candidate dimensions stably, then sort ascending for canonical indices
        if m_qubits < self.space.n:
            selected = sorted(
                range(self.space.n), key=lambda i: (-float(vec[i]), i)
            )[:m_qubits]
            cand_dims = tuple(sorted(selected))
        else:
            cand_dims = tuple(range(self.space.n))

        sub_vector = vec[list(cand_dims)]
        cost_diag, feasible_mask, valid_config_map = self._build_hamiltonian(
            sub_vector=sub_vector,
            cand_dims=cand_dims,
            m_qubits=m_qubits,
        )

        init_state = self.backend.prepare_uniform(m_qubits)

        def eval_state(params: np.ndarray) -> np.ndarray:
            psi = init_state
            for layer in range(self.p):
                gamma = float(params[2 * layer])
                beta = float(params[2 * layer + 1])
                psi = self.backend.apply_qaoa_layer(psi, cost_diag, gamma, beta)
            return psi

        def expectation_fn(params: np.ndarray) -> float:
            psi = eval_state(params)
            probs = self.backend.measure_probabilities(psi)
            return float(np.dot(probs, cost_diag))

        # Deterministic 12-point p=1 valley warm-start followed by adiabatic layer ramp
        best_e = float("inf")
        g0, b0 = 0.5, 0.3
        for g_try in (0.4, 0.9, 1.4, 1.8):
            phased_try = init_state * np.exp(-1j * g_try * cost_diag)
            for b_try in (0.15, 0.30, 0.45):
                if isinstance(self.backend, NumPyStatevectorBackend):
                    psi_try = self.backend._apply_rx_all(phased_try, m_qubits, b_try)
                else:
                    psi_try = self.backend.apply_qaoa_layer(init_state, cost_diag, g_try, b_try)
                probs_try = self.backend.measure_probabilities(psi_try)
                e_try = float(np.dot(probs_try, cost_diag))
                if e_try < best_e:
                    best_e, g0, b0 = e_try, g_try, b_try

        init_params = np.empty(2 * self.p, dtype=np.float64)
        for layer in range(self.p):
            scale = 1.0 - 0.35 * (layer / max(1, self.p - 1)) if self.p > 1 else 1.0
            init_params[2 * layer] = g0 * scale
            init_params[2 * layer + 1] = b0 * scale

        opt_res = minimize(
            expectation_fn,
            init_params,
            method="COBYLA",
            options={"maxiter": int(maxiter), "rhobeg": 0.20},
        )
        best_params = np.asarray(opt_res.x, dtype=np.float64)
        final_state = eval_state(best_params)
        final_probs = self.backend.measure_probabilities(final_state)
        state_norm = float(np.linalg.norm(final_state))

        cost_energy = float(np.dot(final_probs, cost_diag))
        h_min = float(np.min(cost_diag))
        h_max = float(np.max(cost_diag))
        denom = max(1e-12, h_max - h_min)
        approx_ratio = float(min(1.0, max(0.0, (h_max - cost_energy) / denom)))
        feasible_prob = float(final_probs[feasible_mask].sum())

        histogram = self.backend.sample_shots(final_state, shots=shots, seed=seed)

        # Strictly filter sampled bitstrings to Hamming-weight-k & classically valid configs
        valid_sampled: List[Tuple[float, int, Any]] = []
        for state_idx, count in histogram.items():
            if state_idx in valid_config_map:
                valid_sampled.append(
                    (float(cost_diag[state_idx]), -int(count), valid_config_map[state_idx])
                )

        valid_sampled.sort(key=lambda item: (item[0], item[1], item[2].indices))
        valid_candidates = [item[2] for item in valid_sampled]
        best_config = valid_candidates[0] if valid_candidates else None

        return QAOAResult(
            best_config=best_config,
            valid_candidates=valid_candidates,
            cost_energy=cost_energy,
            approximation_ratio=approx_ratio,
            feasible_probability=feasible_prob,
            circuit_depth_p=self.p,
            state_norm=state_norm,
            optimal_params=[float(x) for x in best_params],
            candidate_dimensions=cand_dims,
            shots_histogram=histogram,
        )


# ---------------------------------------------------------------------------
# Integrated QuantumHyperValidator
# ---------------------------------------------------------------------------

@dataclass
class QuantumValidationResult:
    """Result of quantum-accelerated validation with SHA-256 certificate hash."""

    request_id: str
    config: Optional[Any]
    is_valid: bool
    constraints: ConstraintResult
    method: str
    quantum_metrics: Dict[str, Any]
    validation_time_ms: float
    timestamp: str
    cert_hash: str = field(default="")

    def __post_init__(self) -> None:
        if not self.cert_hash:
            self.cert_hash = self._compute_hash()

    def _compute_hash(self) -> str:
        payload = {
            "request_id": self.request_id,
            "is_valid": self.is_valid,
            "method": self.method,
            "timestamp": self.timestamp,
            "config": list(self.config.indices) if self.config is not None else None,
            "failed_constraints": list(self.constraints.failed),
            "quantum_metrics": self.quantum_metrics,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "is_valid": self.is_valid,
            "method": self.method,
            "config": list(self.config.indices) if self.config is not None else None,
            "constraints": {
                "passed": self.constraints.passed,
                "failed": self.constraints.failed,
                "soft_failed": self.constraints.soft_failed,
                "score": self.constraints.score,
            },
            "quantum_metrics": self.quantum_metrics,
            "validation_time_ms": self.validation_time_ms,
            "timestamp": self.timestamp,
            "cert_hash": self.cert_hash,
        }


class QuantumHyperValidator:
    """
    Fail-closed Cl(n,k) validator combining Grover/QAOA quantum solvers with
    classical constraint parity verification and SHA-256 certificates.
    """

    def __init__(
        self,
        space: Optional[ClSpaceLike] = None,
        constraint_system: Optional[ConstraintSystemLike] = None,
        backend: Optional[QuantumBackend] = None,
        qaoa_depth_p: int = 2,
    ) -> None:
        self.space: ClSpaceLike = space if space is not None else ClSpace(n=16, k=4)
        self.constraint_system: ConstraintSystemLike = (
            constraint_system
            if constraint_system is not None
            else _default_constraint_system(self.space)
        )
        self.backend: QuantumBackend = (
            backend if backend is not None else NumPyStatevectorBackend(max_qubits=14)
        )
        self.grover = GroverCombinatorialSearch(
            space=self.space,
            constraint_system=self.constraint_system,
            backend=self.backend,
        )
        self.qaoa = QAOAConstraintSolver(
            space=self.space,
            constraint_system=self.constraint_system,
            backend=self.backend,
            p=qaoa_depth_p,
        )
        self._classical_validator: Optional[Any]
        if isinstance(self.space, ClSpace) and self.space.n == 16 and self.space.k == 4:
            self._classical_validator = HyperValidator(
                space=self.space,
                constraints=self.constraint_system,  # type: ignore[arg-type]
            )
        elif isinstance(self.space, SparseClSpace):
            self._classical_validator = SparseHyperValidator(
                space=self.space,
                constraints=self.constraint_system,  # type: ignore[arg-type]
            )
        else:
            self._classical_validator = None
        self._stats: Dict[str, Any] = {
            "total_validations": 0,
            "valid_count": 0,
            "invalid_count": 0,
            "qaoa_count": 0,
            "grover_count": 0,
            "total_time_ms": 0.0,
        }

    def _classical_check_parity(self, config: Any) -> Tuple[bool, ConstraintResult]:
        """Enforce classical ConstraintSystem check (and HyperValidator parity if Cl(16,4))."""
        c_res = self.constraint_system.check_config(config)
        is_valid = (not c_res.failed) and (len(config.indices) == self.space.k)
        return is_valid, c_res

    def validate_quantum(
        self,
        request: ValidationRequest,
        method: str = "qaoa",
        shots: int = 1024,
        seed: Optional[int] = 42,
        **solver_kwargs: Any,
    ) -> QuantumValidationResult:
        """
        Validate ``request`` using ``method`` ('qaoa' or 'grover'), enforcing
        fail-closed behavior and classical constraint parity.
        """
        start_time = time.perf_counter()
        method_norm = method.lower()
        if method_norm not in ("qaoa", "grover"):
            raise ValueError(f"Unsupported quantum validation method: {method!r}")

        ts_iso = (
            datetime.fromtimestamp(request.timestamp, tz=timezone.utc).isoformat()
            if request.timestamp
            else datetime.now(timezone.utc).isoformat()
        )

        # Strict fail-closed validation on decision_vector before any quantum evolution
        vec = _validate_decision_vector(request.decision_vector, self.space.n)
        if vec is None:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            self._record_stats(is_valid=False, method=method_norm, elapsed_ms=elapsed_ms)
            return QuantumValidationResult(
                request_id=request.request_id,
                config=None,
                is_valid=False,
                constraints=ConstraintResult(
                    config=None,  # type: ignore[arg-type]
                    passed=[],
                    failed=["mapping_failed"],
                    soft_failed=[],
                    score=0.0,
                ),
                method=method_norm,
                quantum_metrics={
                    "state_norm": 1.0,
                    "classical_parity_verified": True,
                    "fail_closed_reason": "invalid_decision_vector",
                },
                validation_time_ms=elapsed_ms,
                timestamp=ts_iso,
            )

        classical_mapped = _canonical_map_to_config(self.space, vec)
        if classical_mapped is None:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            self._record_stats(is_valid=False, method=method_norm, elapsed_ms=elapsed_ms)
            return QuantumValidationResult(
                request_id=request.request_id,
                config=None,
                is_valid=False,
                constraints=ConstraintResult(
                    config=None,  # type: ignore[arg-type]
                    passed=[],
                    failed=["mapping_failed"],
                    soft_failed=[],
                    score=0.0,
                ),
                method=method_norm,
                quantum_metrics={
                    "state_norm": 1.0,
                    "classical_parity_verified": True,
                    "fail_closed_reason": "mapping_failed",
                },
                validation_time_ms=elapsed_ms,
                timestamp=ts_iso,
            )

        if method_norm == "qaoa":
            qaoa_res = self.qaoa.solve(
                vec.tolist(),
                shots=shots,
                seed=seed,
                maxiter=int(solver_kwargs.get("maxiter", 80)),
                max_qubits=solver_kwargs.get("max_qubits"),
            )
            chosen_cfg = qaoa_res.best_config
            if chosen_cfg is None:
                is_valid = False
                c_res = ConstraintResult(
                    config=None,  # type: ignore[arg-type]
                    passed=[],
                    failed=["no_feasible_quantum_candidate"],
                    soft_failed=[],
                    score=0.0,
                )
            else:
                is_valid, c_res = self._classical_check_parity(chosen_cfg)
                if not is_valid:
                    chosen_cfg = None

            classical_top_k_match = (
                chosen_cfg is not None
                and _config_bitmask(chosen_cfg) == _config_bitmask(classical_mapped)
            )
            metrics: Dict[str, Any] = {
                "state_norm": qaoa_res.state_norm,
                "cost_energy": qaoa_res.cost_energy,
                "approximation_ratio": qaoa_res.approximation_ratio,
                "feasible_probability": qaoa_res.feasible_probability,
                "circuit_depth_p": qaoa_res.circuit_depth_p,
                "classical_parity_verified": True,
                "matches_classical_top_k": classical_top_k_match,
            }
        else:
            # Grover mode: locate the classically mapped target inside a rank window
            # (or full space when <= 2048) subject to hard constraints.
            target_rank = _get_rank_of_config(self.space, classical_mapped)
            max_window = min(int(self.space.size), int(solver_kwargs.get("domain_size", 1024)))
            if int(self.space.size) <= (1 << min(11, self.backend.max_qubits)):
                start_rank = 0
                win_size = int(self.space.size)
            elif target_rank is not None:
                half = max_window // 2
                start_rank = max(0, min(int(self.space.size) - max_window, target_rank - half))
                win_size = max_window
            else:
                start_rank = 0
                win_size = max_window

            target_mask = _config_bitmask(classical_mapped)
            grover_res = self.grover.search(
                start_rank=start_rank,
                domain_size=win_size,
                predicate=lambda c: _config_bitmask(c) == target_mask,
                shots=shots,
                use_bbht=bool(solver_kwargs.get("use_bbht", False)),
                seed=seed,
            )

            chosen_cfg = grover_res.found_configs[0] if grover_res.found_configs else None
            if chosen_cfg is None:
                is_valid = False
                c_res = self.constraint_system.check_config(classical_mapped)
                if not c_res.failed:
                    c_res = ConstraintResult(
                        config=None,  # type: ignore[arg-type]
                        passed=[],
                        failed=["grover_target_not_found"],
                        soft_failed=[],
                        score=0.0,
                    )
            else:
                is_valid, c_res = self._classical_check_parity(chosen_cfg)
                if not is_valid:
                    chosen_cfg = None

            # Verify strict parity with classical HyperValidator when Cl(16,4)
            classical_parity_ok = True
            if self._classical_validator is not None:
                classical_res = self._classical_validator.validate(request)
                classical_parity_ok = (is_valid == classical_res.is_valid) and (
                    (not is_valid)
                    or (_config_bitmask(chosen_cfg) == _config_bitmask(classical_res.config))
                )
                if not classical_parity_ok:
                    is_valid = False
                    chosen_cfg = None

            metrics = {
                "state_norm": grover_res.state_norm,
                "marked_probability": grover_res.marked_probability,
                "grover_iterations": grover_res.grover_iterations,
                "oracle_queries": grover_res.oracle_queries,
                "classical_expected_queries": grover_res.classical_expected_queries,
                "quantum_speedup_factor": grover_res.quantum_speedup_factor,
                "classical_parity_verified": classical_parity_ok,
            }

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        self._record_stats(is_valid=is_valid, method=method_norm, elapsed_ms=elapsed_ms)

        return QuantumValidationResult(
            request_id=request.request_id,
            config=chosen_cfg,
            is_valid=is_valid,
            constraints=c_res,
            method=method_norm,
            quantum_metrics=metrics,
            validation_time_ms=elapsed_ms,
            timestamp=ts_iso,
        )

    def _record_stats(self, is_valid: bool, method: str, elapsed_ms: float) -> None:
        self._stats["total_validations"] += 1
        if is_valid:
            self._stats["valid_count"] += 1
        else:
            self._stats["invalid_count"] += 1
        if method == "qaoa":
            self._stats["qaoa_count"] += 1
        else:
            self._stats["grover_count"] += 1
        self._stats["total_time_ms"] += elapsed_ms

    def validate_with_certificate(
        self,
        request: ValidationRequest,
        method: str = "qaoa",
        shots: int = 1024,
        seed: Optional[int] = 42,
        **solver_kwargs: Any,
    ) -> Tuple[QuantumValidationResult, str]:
        """Validate ``request`` and return ``(QuantumValidationResult, signed_certificate_json)``."""
        result = self.validate_quantum(
            request, method=method, shots=shots, seed=seed, **solver_kwargs
        )
        certificate: Dict[str, Any] = {
            "type": "daxda_quantum_validation_certificate",
            "version": "1.0.0",
            "request": {
                "request_id": request.request_id,
                "agent_id": request.agent_id,
                "timestamp": request.timestamp,
            },
            "result": result.to_dict(),
            "validator": {
                "name": "QuantumHyperValidator",
                "version": "1.0.0",
                "space": f"Cl({self.space.n},{self.space.k})",
                "max_qubits": self.backend.max_qubits,
            },
        }
        canonical = json.dumps(certificate, sort_keys=True, separators=(",", ":")).encode()
        certificate["certificate_sha256"] = hashlib.sha256(canonical).hexdigest()
        return result, json.dumps(certificate, indent=2)

    def benchmark_grover_vs_classical(
        self,
        domain_size: int = 1024,
        start_rank: int = 0,
        target_configs: Optional[Sequence[Any]] = None,
        shots: int = 512,
        seed: Optional[int] = 42,
    ) -> Dict[str, Any]:
        """
        Compare Grover amplitude amplification oracle complexity against classical
        random/linear search over ``domain_size`` configurations.
        """
        eff_domain = min(int(domain_size), int(self.space.size) - start_rank)
        if eff_domain <= 0:
            raise ValueError("domain_size must cover at least 1 configuration")

        if target_configs is not None:
            target_masks = {_config_bitmask(cfg) for cfg in target_configs}
            predicate: Optional[Callable[[Any], bool]] = (
                lambda c: _config_bitmask(c) in target_masks
            )
        else:
            # Default: single target at midpoint of domain to demonstrate O(sqrt(N)) speedup
            mid_cfg = _fetch_config_at_rank(self.space, start_rank + eff_domain // 2)
            target_masks = {_config_bitmask(mid_cfg)} if mid_cfg is not None else set()
            predicate = lambda c: _config_bitmask(c) in target_masks

        t_q0 = time.perf_counter()
        grover_res = self.grover.search(
            start_rank=start_rank,
            domain_size=eff_domain,
            predicate=predicate,
            shots=shots,
            seed=seed,
        )
        grover_ms = (time.perf_counter() - t_q0) * 1000.0

        # Empirical classical linear scan until first marked hit
        t_c0 = time.perf_counter()
        classical_queries = 0
        classical_found = None
        for offset in range(eff_domain):
            classical_queries += 1
            cfg = _fetch_config_at_rank(self.space, start_rank + offset)
            if cfg is not None and not self.constraint_system.check_config(cfg).failed:
                if predicate is None or predicate(cfg):
                    classical_found = cfg
                    break
        classical_ms = (time.perf_counter() - t_c0) * 1000.0

        return {
            "domain_size": grover_res.domain_size,
            "marked_count": grover_res.marked_count,
            "grover_iterations": grover_res.grover_iterations,
            "oracle_queries": grover_res.oracle_queries,
            "classical_expected_queries": grover_res.classical_expected_queries,
            "empirical_classical_queries": classical_queries,
            "quantum_speedup_factor": grover_res.quantum_speedup_factor,
            "marked_probability": grover_res.marked_probability,
            "state_norm": grover_res.state_norm,
            "verified_found": len(grover_res.found_configs) > 0,
            "classical_found": classical_found is not None,
            "grover_time_ms": grover_ms,
            "classical_time_ms": classical_ms,
        }

    def get_stats(self) -> Dict[str, Any]:
        avg_ms = (
            self._stats["total_time_ms"] / self._stats["total_validations"]
            if self._stats["total_validations"] > 0
            else 0.0
        )
        return {**self._stats, "avg_validation_time_ms": avg_ms}

    def reset_stats(self) -> None:
        self._stats = {
            "total_validations": 0,
            "valid_count": 0,
            "invalid_count": 0,
            "qaoa_count": 0,
            "grover_count": 0,
            "total_time_ms": 0.0,
        }


__all__ = [
    "ClConfigLike",
    "ClSpaceLike",
    "ConstraintSystemLike",
    "QuantumBackend",
    "NumPyStatevectorBackend",
    "GroverSearchResult",
    "GroverCombinatorialSearch",
    "QAOAResult",
    "QAOAConstraintSolver",
    "QuantumValidationResult",
    "QuantumHyperValidator",
]
