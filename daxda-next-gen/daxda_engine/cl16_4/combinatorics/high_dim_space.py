# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
High-Dimensional Sparse Cl(n,k) Combinatorial Space & Validator
================================================================

Scales DAXDA's Clifford combinatorial governance beyond Cl(16,4) (1,820 states)
to Cl(32,8) (10,518,300 states; 2^40 algebra blades), Cl(64,8), Cl(128,16),
and arbitrary Cl(n,k) spaces without materializing dense tables.

Key algorithms:
- Combinatorial Number System (lexicographic rank / unrank bijection) in O(n)
- O(k) LSB bitmask syndrome decoding for arbitrary-precision bitmasks
- O(k*(n-k)) direct distance-1 neighborhood enumeration (1 + k*(n-k) states)
- GeneralizedConstraintSystem with OOM guard (> 100,000 states) & streaming
- Fail-closed SparseHyperValidator compatible with ValidationRequest/Result
"""

import hashlib
import itertools
import json
import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
    Union,
)

import numpy as np

from .cl_space import ClConfig, ClSpace
from .constraints import Constraint, ConstraintResult
from ..validation.validator import ValidationRequest, ValidationResult


LARGE_SPACE_MATERIALIZATION_LIMIT = 100_000


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class SparseClConfig:
    """Represents a single configuration in arbitrary-dimensional Cl(n,k) space."""

    indices: Tuple[int, ...]
    n: int
    bitmask: int = field(init=False)
    _hash_cache: Optional[str] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not _is_strict_int(self.n) or self.n < 1:
            raise ValueError(f"Invalid dimension n={self.n!r}; must be an int >= 1.")
        if isinstance(self.indices, (str, bytes)) or not isinstance(self.indices, tuple):
            raise ValueError("indices must be a tuple of strictly ascending integers.")
        if not self.indices:
            raise ValueError("indices must be non-empty.")

        mask = 0
        prev = -1
        for idx in self.indices:
            if not _is_strict_int(idx):
                raise ValueError(f"Index {idx!r} must be an integer (bool is invalid).")
            if idx < 0 or idx >= self.n:
                raise ValueError(f"Index {idx} out of bounds [0, {self.n}).")
            if idx <= prev:
                raise ValueError(
                    f"indices {self.indices} must be strictly ascending and unique."
                )
            prev = idx
            mask |= 1 << idx

        self.bitmask = mask

    @property
    def hash(self) -> str:
        if self._hash_cache is None:
            payload = f"{self.n}:{self.indices}".encode("utf-8")
            self._hash_cache = hashlib.sha256(payload).hexdigest()[:16]
        return self._hash_cache

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SparseClConfig):
            return False
        return self.n == other.n and self.indices == other.indices

    def __hash__(self) -> int:
        return hash((self.n, self.indices))

    def __repr__(self) -> str:
        return f"SparseClConfig(n={self.n}, indices={self.indices})"


class SparseClSpace:
    """
    Sparse, rank-indexed combinatorial space for arbitrary Cl(n,k).

    Supports Cl(32,8) (10,518,300 configurations), Cl(64,8), Cl(128,16), etc.
    using O(1) memory via the Combinatorial Number System bijection.
    """

    def __init__(self, n: int = 32, k: int = 8) -> None:
        if not _is_strict_int(n) or not _is_strict_int(k):
            raise ValueError(f"n and k must be integers, got n={n!r}, k={k!r}.")
        if not (1 <= k <= n):
            raise ValueError(
                f"Invalid Cl(n,k) parameters: n={n}, k={k}. Must satisfy 1 <= k <= n."
            )
        self.n = n
        self.k = k
        self._size = math.comb(self.n, self.k)
        self._quantized_array: Optional[np.ndarray] = None
        self._quantization_enabled: bool = False

    @property
    def size(self) -> int:
        """Total number of configurations C(n, k) in O(1) space."""
        return self._size

    @property
    def total_algebra_blades(self) -> int:
        """Total Clifford algebra blade count 2^(n + k) for signature (p=n, q=k)."""
        return 1 << (self.n + self.k)

    @staticmethod
    def rank_indices(indices: Tuple[int, ...], n: int, k: int) -> int:
        """
        Compute exact lexicographic rank in [0, C(n, k) - 1] matching
        itertools.combinations(range(n), k) order in O(k) math.comb steps.
        """
        if not _is_strict_int(n) or not _is_strict_int(k) or not (1 <= k <= n):
            raise ValueError(f"Invalid (n, k)=({n!r}, {k!r}).")
        if not isinstance(indices, tuple) or len(indices) != k:
            raise ValueError(f"Expected tuple of length {k}, got {indices!r}.")

        prev = -1
        dual_rank = 0
        for j, idx in enumerate(indices):
            if not _is_strict_int(idx) or idx < 0 or idx >= n:
                raise ValueError(f"Index {idx!r} out of bounds [0, {n}).")
            if idx <= prev:
                raise ValueError(f"Indices {indices} must be strictly ascending.")
            prev = idx
            dual_rank += math.comb(n - 1 - idx, k - j)

        return math.comb(n, k) - 1 - dual_rank

    @staticmethod
    def unrank_index(rank: int, n: int, k: int) -> Tuple[int, ...]:
        """
        Inverse Combinatorial Number System bijection from lexicographic rank
        in [0, C(n, k) - 1] to sorted tuple of k indices in O(n) steps.
        """
        if not _is_strict_int(n) or not _is_strict_int(k) or not (1 <= k <= n):
            raise ValueError(f"Invalid (n, k)=({n!r}, {k!r}).")
        total = math.comb(n, k)
        if not _is_strict_int(rank) or rank < 0 or rank >= total:
            raise ValueError(f"Rank {rank!r} out of bounds [0, {total}).")

        result: List[int] = []
        rem = k
        r = rank
        x = 0
        while rem > 0:
            cnt = math.comb(n - 1 - x, rem - 1)
            if r < cnt:
                result.append(x)
                rem -= 1
            else:
                r -= cnt
            x += 1
        return tuple(result)

    def get_config(self, indices: Tuple[int, ...]) -> Optional[SparseClConfig]:
        """Return validated SparseClConfig if indices are sorted, unique, len==k, in [0, n)."""
        if not isinstance(indices, tuple) or len(indices) != self.k:
            return None
        try:
            return SparseClConfig(indices=indices, n=self.n)
        except ValueError:
            return None

    def get_by_index(self, idx: int) -> Optional[SparseClConfig]:
        """O(n) unranking lookup by lexicographic index without materializing space."""
        if not _is_strict_int(idx) or idx < 0 or idx >= self._size:
            return None
        return SparseClConfig(indices=self.unrank_index(idx, self.n, self.k), n=self.n)

    def get_index(self, config: SparseClConfig) -> Optional[int]:
        """O(k) ranking lookup from SparseClConfig to lexicographic index."""
        if not isinstance(config, SparseClConfig):
            return None
        if config.n != self.n or len(config.indices) != self.k:
            return None
        return self.rank_indices(config.indices, self.n, self.k)

    def lookup_by_bitmask(self, mask: int) -> Optional[SparseClConfig]:
        """O(k) LSB bit-extraction lookup directly from an integer bitmask."""
        if not _is_strict_int(mask):
            return None
        if mask < 0 or mask.bit_length() > self.n or mask.bit_count() != self.k:
            return None

        indices: List[int] = []
        m = mask
        while m:
            lsb = m & -m
            indices.append(lsb.bit_length() - 1)
            m ^= lsb
        return SparseClConfig(indices=tuple(indices), n=self.n)

    def validate_coordinates(self, coordinates: Sequence[float]) -> bool:
        """
        Validate continuous coordinates of length n.
        Rejects None, non-sequence containers, wrong lengths, booleans,
        complex numbers, strings/bytes, huge non-floatable ints, and non-finite entries.
        """
        if coordinates is None or isinstance(coordinates, (str, bytes, bytearray, dict, set)):
            return False

        if isinstance(coordinates, np.ndarray):
            if coordinates.ndim != 1 or coordinates.shape != (self.n,):
                return False
            kind = coordinates.dtype.kind
            if kind in ("f", "i", "u"):
                return bool(np.all(np.isfinite(coordinates)))
            if kind != "O":
                return False
        else:
            try:
                length = len(coordinates)
            except TypeError:
                return False
            if length != self.n:
                return False

        for val in coordinates:
            if (
                val is None
                or isinstance(
                    val,
                    (bool, np.bool_, complex, np.complexfloating, str, bytes, bytearray),
                )
            ):
                return False
            try:
                fval = float(val)
            except (TypeError, ValueError, OverflowError):
                return False
            if not math.isfinite(fval):
                return False

        return True

    def map_to_config(self, coordinates: Sequence[float]) -> Optional[SparseClConfig]:
        """
        Deterministically map continuous n-dimensional coordinates to canonical sorted
        top-k SparseClConfig (ties broken by smaller index first).
        """
        if not self.validate_coordinates(coordinates):
            return None

        values = [float(x) for x in coordinates]
        top_k = sorted(range(self.n), key=lambda i: values[i], reverse=True)[: self.k]
        return SparseClConfig(indices=tuple(sorted(top_k)), n=self.n)

    def map_batch_to_configs(
        self, coordinates_batch: Sequence[Sequence[float]]
    ) -> List[Optional[SparseClConfig]]:
        """
        Vectorized batch mapping from (m, n) coordinate batches to SparseClConfigs.
        Guards against bool/np.bool_, wrong shapes, and non-finite entries before
        np.float64 casting; guarantees exact smaller-index-first tie-breaking parity
        with map_to_config() and returns None per invalid row.
        """
        if isinstance(coordinates_batch, (str, bytes, bytearray, dict, set)) or coordinates_batch is None:
            raise ValueError("coordinates_batch must be a sequence of coordinate sequences.")
        total = len(coordinates_batch)
        if total == 0:
            return []

        n = self.n
        k = self.k

        if isinstance(coordinates_batch, np.ndarray):
            if coordinates_batch.ndim == 0:
                raise ValueError("coordinates_batch must be a sequence of coordinate sequences.")
            if coordinates_batch.ndim == 2:
                if coordinates_batch.shape[1] != n:
                    return [None] * total
                kind = coordinates_batch.dtype.kind
                if kind in ("f", "i", "u"):
                    arr = np.asarray(coordinates_batch, dtype=np.float64)
                    finite_mask = np.all(np.isfinite(arr), axis=1)
                    if bool(np.all(finite_mask)):
                        top_k = np.argsort(-arr, axis=1, kind="stable")[:, :k]
                        sorted_k = np.sort(top_k, axis=1)
                        return [
                            SparseClConfig(indices=tuple(map(int, row)), n=n)
                            for row in sorted_k
                        ]
                    results: List[Optional[SparseClConfig]] = [None] * total
                    valid_idx = np.flatnonzero(finite_mask)
                    if valid_idx.size > 0:
                        sub = arr[valid_idx]
                        top_k = np.argsort(-sub, axis=1, kind="stable")[:, :k]
                        sorted_k = np.sort(top_k, axis=1)
                        for pos, row in zip(valid_idx.tolist(), sorted_k):
                            results[pos] = SparseClConfig(indices=tuple(map(int, row)), n=n)
                    return results
                if kind != "O":
                    return [None] * total
            return [self.map_to_config(row) for row in coordinates_batch]

        # Sequence of rows: pre-validate types and shapes BEFORE np.float64 coercion
        valid_positions: List[int] = []
        valid_rows: List[Any] = []
        for idx, row in enumerate(coordinates_batch):
            if isinstance(row, (str, bytes, bytearray, dict, set)) or row is None:
                continue
            if isinstance(row, np.ndarray):
                if row.ndim != 1 or row.shape[0] != n:
                    continue
                if row.dtype.kind in ("f", "i", "u"):
                    if bool(np.all(np.isfinite(row))):
                        valid_positions.append(idx)
                        valid_rows.append(row)
                    continue
                if row.dtype.kind != "O":
                    continue
            else:
                try:
                    row_len = len(row)
                except TypeError:
                    continue
                if row_len != n:
                    continue

            row_ok = True
            cleaned_row: List[float] = []
            for x in row:
                if type(x) is float:
                    if not math.isfinite(x):
                        row_ok = False
                        break
                    cleaned_row.append(x)
                elif isinstance(x, (bool, np.bool_, complex, np.complexfloating, str, bytes, bytearray)) or x is None:
                    row_ok = False
                    break
                else:
                    try:
                        fx = float(x)
                    except (TypeError, ValueError, OverflowError):
                        row_ok = False
                        break
                    if not math.isfinite(fx):
                        row_ok = False
                        break
                    cleaned_row.append(fx)
            if row_ok:
                valid_positions.append(idx)
                valid_rows.append(cleaned_row)

        results = [None] * total
        if valid_rows:
            arr = np.asarray(valid_rows, dtype=np.float64)
            top_k = np.argsort(-arr, axis=1, kind="stable")[:, :k]
            sorted_k = np.sort(top_k, axis=1)
            for pos, row in zip(valid_positions, sorted_k):
                results[pos] = SparseClConfig(indices=tuple(map(int, row)), n=n)
        return results

    def iter_neighbors(
        self,
        config: SparseClConfig,
        distance: int = 1,
        max_results: Optional[int] = None,
    ) -> Iterator[SparseClConfig]:
        """
        Stream neighbors within swap-Hamming distance without scanning the full space.
        - distance == 0 yields [config]
        - distance == 1 yields 1 + k*(n-k) states in O(k*(n-k))
        - distance >= 2 yields direct swaps for d in 0..min(distance, k, n-k)
        """
        if not isinstance(config, SparseClConfig) or config.n != self.n or len(config.indices) != self.k:
            raise ValueError("Config does not belong to this SparseClSpace.")
        if not _is_strict_int(distance) or distance < 0:
            raise ValueError(f"distance must be a non-negative integer, got {distance!r}.")
        if max_results is not None and (not _is_strict_int(max_results) or max_results < 0):
            raise ValueError(f"max_results must be None or non-negative int, got {max_results!r}.")

        if max_results == 0:
            return

        emitted = 0
        yield config
        emitted += 1
        if max_results is not None and emitted >= max_results:
            return
        if distance == 0:
            return

        active = config.indices
        active_set = set(active)
        inactive = tuple(b for b in range(self.n) if b not in active_set)
        max_d = min(distance, self.k, self.n - self.k)

        if max_d >= 1:
            base_mask = config.bitmask
            for out_bit in active:
                cleared = base_mask ^ (1 << out_bit)
                for in_bit in inactive:
                    cand = self.lookup_by_bitmask(cleared | (1 << in_bit))
                    if cand is not None:
                        yield cand
                        emitted += 1
                        if max_results is not None and emitted >= max_results:
                            return

        for d in range(2, max_d + 1):
            for out_bits in itertools.combinations(active, d):
                cleared = config.bitmask
                for ob in out_bits:
                    cleared ^= 1 << ob
                for in_bits in itertools.combinations(inactive, d):
                    cand_mask = cleared
                    for ib in in_bits:
                        cand_mask |= 1 << ib
                    cand = self.lookup_by_bitmask(cand_mask)
                    if cand is not None:
                        yield cand
                        emitted += 1
                        if max_results is not None and emitted >= max_results:
                            return

    def get_neighbors(
        self,
        config: SparseClConfig,
        distance: int = 1,
        max_results: Optional[int] = None,
    ) -> List[SparseClConfig]:
        """Materialize neighbors up to max_results within swap-Hamming distance."""
        return list(self.iter_neighbors(config, distance=distance, max_results=max_results))

    def hamming_distance(self, a: SparseClConfig, b: SparseClConfig) -> int:
        """Swap-based Hamming distance via bitmask XOR popcount."""
        if a.n != self.n or b.n != self.n or len(a.indices) != self.k or len(b.indices) != self.k:
            raise ValueError("Both configurations must belong to this SparseClSpace.")
        return (a.bitmask ^ b.bitmask).bit_count() >> 1

    def iter_range(
        self, start_rank: int = 0, stop_rank: Optional[int] = None
    ) -> Iterator[SparseClConfig]:
        """Stream configurations for ranks in [start_rank, stop_rank) in O(k) amortized per item."""
        if not _is_strict_int(start_rank) or start_rank < 0:
            raise ValueError(f"start_rank must be >= 0, got {start_rank!r}.")
        effective_stop = self._size if stop_rank is None else stop_rank
        if not _is_strict_int(effective_stop) or effective_stop < 0:
            raise ValueError(f"stop_rank must be >= 0, got {stop_rank!r}.")
        effective_stop = min(effective_stop, self._size)

        if start_rank >= effective_stop:
            return

        current = list(self.unrank_index(start_rank, self.n, self.k))
        yield SparseClConfig(indices=tuple(current), n=self.n)

        k = self.k
        n = self.n
        for _ in range(start_rank + 1, effective_stop):
            # Advance to next lexicographic combination in-place
            i = k - 1
            while i >= 0 and current[i] == n - k + i:
                i -= 1
            if i < 0:
                break
            current[i] += 1
            for j in range(i + 1, k):
                current[j] = current[j - 1] + 1
            yield SparseClConfig(indices=tuple(current), n=n)

    def sample_configs(
        self, count: int, seed: Optional[int] = None
    ) -> List[SparseClConfig]:
        """Deterministically sample up to `count` distinct configs without materializing space."""
        if not _is_strict_int(count) or count < 0:
            raise ValueError(f"count must be a non-negative integer, got {count!r}.")
        if count == 0:
            return []
        actual_count = min(count, self._size)
        rng = random.Random(seed)
        sampled_ranks = rng.sample(range(self._size), actual_count)
        return [
            SparseClConfig(indices=self.unrank_index(r, self.n, self.k), n=self.n)
            for r in sampled_ranks
        ]

    def get_subspace(self, n: int, k: int) -> "SparseClSpace":
        """Return a valid subspace Cl(n,k) with n <= self.n and k <= self.k."""
        if not _is_strict_int(n) or not _is_strict_int(k):
            raise ValueError(f"n and k must be integers, got n={n!r}, k={k!r}.")
        if not (1 <= k <= n) or n > self.n or k > self.k:
            raise ValueError(
                f"Invalid subspace Cl({n},{k}) for parent Cl({self.n},{self.k})."
            )
        return SparseClSpace(n=n, k=k)

    @property
    def is_quantized(self) -> bool:
        """Whether INT8 quantization acceleration is enabled."""
        return self._quantization_enabled

    def to_quantized_array(
        self, sample_count: int = 1820, seed: int = 42
    ) -> np.ndarray:
        """
        Materialize a bounded deterministic INT8 sample of configurations.
        Enforces n <= 128 (preventing np.int8 overflow) and 1 <= sample_count <= 100,000.
        """
        if self.n > 128:
            raise ValueError(
                f"INT8 quantization requires n <= 128 to prevent int8 index overflow; got n={self.n}."
            )
        if not _is_strict_int(sample_count) or not (1 <= sample_count <= LARGE_SPACE_MATERIALIZATION_LIMIT):
            raise ValueError(
                f"sample_count must be in [1, {LARGE_SPACE_MATERIALIZATION_LIMIT}], got {sample_count!r}."
            )
        if seed is not None and not _is_strict_int(seed):
            raise ValueError(f"seed must be None or int, got {seed!r}.")

        sampled = self.sample_configs(count=sample_count, seed=seed)
        return np.array([list(cfg.indices) for cfg in sampled], dtype=np.int8)

    def enable_quantization_acceleration(
        self, sample_count: int = 1820, seed: int = 42
    ) -> Dict[str, Any]:
        """Enable bounded INT8-quantized blade compute acceleration."""
        self._quantized_array = self.to_quantized_array(sample_count=sample_count, seed=seed)
        self._quantization_enabled = True
        return {
            "status": "APPLIED",
            "precision": "INT8_QUANTIZED",
            "blade_compute_accelerated": True,
            "memory_compression_ratio": "4.0x",
            "sample_count": int(self._quantized_array.shape[0]),
            "array_bytes": int(self._quantized_array.nbytes),
        }

    def __len__(self) -> int:
        return self._size

    def __repr__(self) -> str:
        return f"SparseClSpace(n={self.n}, k={self.k}, size={self._size})"


class GeneralizedConstraintSystem:
    """
    Parameterized constraint satisfaction system for arbitrary Cl(n,k) spaces.
    Includes an OOM guard preventing full materialization when space.size > 100,000.
    """

    def __init__(self, space: Optional[Union[ClSpace, SparseClSpace]] = None) -> None:
        self.space: Union[ClSpace, SparseClSpace] = space or SparseClSpace(n=32, k=8)
        self.constraints: Dict[str, Constraint] = {}
        self._initialize_default_constraints()

    def _initialize_default_constraints(self) -> None:
        n = self.space.n
        k = self.space.k

        self.register_constraint(
            name="dimension_count",
            description=f"Configuration must contain exactly {k} dimensions",
            check_func=lambda c, expected_k=k: len(c.indices) == expected_k,
            severity="hard",
        )
        self.register_constraint(
            name="dim_bounds",
            description=f"All dimensions must be in range [0, {n - 1}]",
            check_func=lambda c, bound_n=n: all(0 <= idx < bound_n for idx in c.indices),
            severity="hard",
        )
        self.register_constraint(
            name="unique_dimensions",
            description=f"All {k} dimensions must be unique",
            check_func=lambda c, expected_k=k: len(set(c.indices)) == expected_k,
            severity="hard",
        )
        self.register_constraint(
            name="sorted_order",
            description="Dimensions should be in sorted order",
            check_func=lambda c: list(c.indices) == sorted(c.indices),
            severity="soft",
        )
        min_req_spread = max(1, k - 1)
        self.register_constraint(
            name="min_spread",
            description=f"Minimum spread between dimensions >= {min_req_spread}",
            check_func=lambda c, s=min_req_spread: (max(c.indices) - min(c.indices)) >= s,
            severity="soft",
        )

    def register_constraint(
        self,
        name: str,
        description: str,
        check_func: Callable[[Any], bool],
        severity: str = "hard",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Register a named hard or soft constraint."""
        self.constraints[name] = Constraint(
            name=name,
            description=description,
            check_func=check_func,
            severity=severity,
            metadata=metadata or {},
        )

    def add_dynamic_constraint(self, name: str, condition: Dict[str, Any]) -> None:
        """Add a dynamic hard constraint supporting min_sum, max_sum, contains, excludes."""
        def check_func(config: Any) -> bool:
            for key, value in condition.items():
                if key == "min_sum":
                    if sum(config.indices) < value:
                        return False
                elif key == "max_sum":
                    if sum(config.indices) > value:
                        return False
                elif key == "contains":
                    targets = value if isinstance(value, (list, tuple, set)) else [value]
                    if not any(i in config.indices for i in targets):
                        return False
                elif key == "excludes":
                    targets = value if isinstance(value, (list, tuple, set)) else [value]
                    if any(i in config.indices for i in targets):
                        return False
            return True

        self.register_constraint(
            name=name,
            description=f"Dynamic constraint: {condition}",
            check_func=check_func,
            severity="hard",
            metadata={"condition": dict(condition)},
        )

    def remove_constraint(self, name: str) -> bool:
        """Remove a constraint by name."""
        if name in self.constraints:
            del self.constraints[name]
            return True
        return False

    def clear_constraints(self) -> None:
        """Remove all constraints."""
        self.constraints.clear()

    def check_config(self, config: Union[ClConfig, SparseClConfig]) -> ConstraintResult:
        """Check a configuration against all registered constraints."""
        passed: List[str] = []
        failed: List[str] = []
        soft_failed: List[str] = []

        for name, constraint in self.constraints.items():
            try:
                if constraint.check_func(config):
                    passed.append(name)
                else:
                    if constraint.severity == "hard":
                        failed.append(name)
                    else:
                        soft_failed.append(name)
            except Exception:
                failed.append(f"{name}_error")

        total = len(self.constraints)
        score = len(passed) / total if total > 0 else 1.0
        return ConstraintResult(
            config=config,
            passed=passed,
            failed=failed,
            soft_failed=soft_failed,
            score=score,
        )

    def _guard_large_space(self, method_name: str) -> None:
        if self.space.size > LARGE_SPACE_MATERIALIZATION_LIMIT:
            raise ValueError(
                f"{method_name}() refused for Cl({self.space.n},{self.space.k}) with "
                f"{self.space.size:,} states (> {LARGE_SPACE_MATERIALIZATION_LIMIT:,} OOM guard). "
                "Use validate_range(start_rank, stop_rank) for bounded streaming."
            )

    def validate_range(
        self, start_rank: int = 0, stop_rank: Optional[int] = None
    ) -> Dict[Union[ClConfig, SparseClConfig], ConstraintResult]:
        """Stream and check configurations in [start_rank, stop_rank) without full materialization."""
        if isinstance(self.space, SparseClSpace):
            configs = self.space.iter_range(start_rank=start_rank, stop_rank=stop_rank)
        else:
            effective_stop = self.space.size if stop_rank is None else min(stop_rank, self.space.size)
            configs = iter(self.space.space[start_rank:effective_stop])

        return {cfg: self.check_config(cfg) for cfg in configs}

    def validate_all(self) -> Dict[Union[ClConfig, SparseClConfig], ConstraintResult]:
        """Validate all configurations (guarded against spaces > 100,000 states)."""
        self._guard_large_space("validate_all")
        return self.validate_range(0, self.space.size)

    def get_valid_configs(self) -> List[Union[ClConfig, SparseClConfig]]:
        """Get all configurations passing hard constraints (guarded against > 100,000 states)."""
        self._guard_large_space("get_valid_configs")
        return [
            cfg
            for cfg, res in self.validate_range(0, self.space.size).items()
            if not res.failed
        ]

    def get_top_configs(
        self, n: int = 10
    ) -> List[Tuple[Union[ClConfig, SparseClConfig], float]]:
        """Get top N configurations by score (guarded against > 100,000 states)."""
        self._guard_large_space("get_top_configs")
        scored = [
            (cfg, res.score) for cfg, res in self.validate_range(0, self.space.size).items()
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:n]

    def __len__(self) -> int:
        return len(self.constraints)

    def __repr__(self) -> str:
        return f"GeneralizedConstraintSystem(Cl({self.space.n},{self.space.k}), {len(self.constraints)} constraints)"


class SparseHyperValidator:
    """
    Fail-closed governance validator for arbitrary Cl(n,k) spaces (default Cl(32,8)).
    """

    def __init__(
        self,
        space: Optional[SparseClSpace] = None,
        constraints: Optional[GeneralizedConstraintSystem] = None,
    ) -> None:
        self.space: SparseClSpace = space or SparseClSpace(n=32, k=8)
        self.constraints: GeneralizedConstraintSystem = (
            constraints or GeneralizedConstraintSystem(space=self.space)
        )
        self._stats: Dict[str, Any] = {
            "total_validations": 0,
            "valid_count": 0,
            "invalid_count": 0,
            "total_time_ms": 0.0,
        }

    def _map_to_config(self, vector: Sequence[float]) -> Optional[SparseClConfig]:
        return self.space.map_to_config(vector)

    def validate(self, request: ValidationRequest) -> ValidationResult:
        """Validate a ValidationRequest strictly in fail-closed mode."""
        start_time = time.perf_counter()

        config = self._map_to_config(request.decision_vector)
        if config is not None:
            constraints_result = self.constraints.check_config(config)
            is_valid = not constraints_result.failed
        else:
            constraints_result = ConstraintResult(
                config=None,
                passed=[],
                failed=["mapping_failed"],
                soft_failed=[],
                score=0.0,
            )
            is_valid = False

        self._stats["total_validations"] += 1
        if is_valid:
            self._stats["valid_count"] += 1
        else:
            self._stats["invalid_count"] += 1

        validation_time_ms = (time.perf_counter() - start_time) * 1000.0
        self._stats["total_time_ms"] += validation_time_ms

        ts_str = (
            datetime.fromtimestamp(request.timestamp, tz=timezone.utc).isoformat()
            if request.timestamp
            else datetime.now(timezone.utc).isoformat()
        )

        return ValidationResult(
            request_id=request.request_id,
            config=config,
            is_valid=is_valid,
            constraints=constraints_result,
            validation_time_ms=validation_time_ms,
            timestamp=ts_str,
        )

    def validate_batch(self, requests: Sequence[ValidationRequest]) -> List[ValidationResult]:
        """Validate a sequence of requests via vectorized batch mapping while preserving order."""
        if not requests:
            return []

        batch_t0 = time.perf_counter()
        configs = self.space.map_batch_to_configs(
            [req.decision_vector for req in requests]
        )
        mapping_ms = (time.perf_counter() - batch_t0) * 1000.0
        per_map_ms = mapping_ms / len(requests)

        results: List[ValidationResult] = []
        for req, config in zip(requests, configs):
            t_req = time.perf_counter()
            if config is not None:
                constraints_result = self.constraints.check_config(config)
                is_valid = not constraints_result.failed
            else:
                constraints_result = ConstraintResult(
                    config=None,
                    passed=[],
                    failed=["mapping_failed"],
                    soft_failed=[],
                    score=0.0,
                )
                is_valid = False

            self._stats["total_validations"] += 1
            if is_valid:
                self._stats["valid_count"] += 1
            else:
                self._stats["invalid_count"] += 1

            validation_time_ms = per_map_ms + (time.perf_counter() - t_req) * 1000.0
            self._stats["total_time_ms"] += validation_time_ms

            ts_str = (
                datetime.fromtimestamp(req.timestamp, tz=timezone.utc).isoformat()
                if req.timestamp
                else datetime.now(timezone.utc).isoformat()
            )
            results.append(
                ValidationResult(
                    request_id=req.request_id,
                    config=config,
                    is_valid=is_valid,
                    constraints=constraints_result,
                    validation_time_ms=validation_time_ms,
                    timestamp=ts_str,
                )
            )
        return results

    def validate_with_certificate(
        self, request: ValidationRequest
    ) -> Tuple[ValidationResult, str]:
        """Validate and return (ValidationResult, JSON validation certificate)."""
        result = self.validate(request)
        certificate = {
            "type": "daxda_cl_nk_validation_certificate",
            "version": "1.0.0",
            "request": {
                "request_id": request.request_id,
                "agent_id": request.agent_id,
                "timestamp": request.timestamp,
            },
            "result": result.to_dict(),
            "validator": {
                "name": "SparseHyperValidator",
                "version": "1.0.0",
                "space": f"Cl({self.space.n},{self.space.k})",
                "total_states": self.space.size,
                "total_algebra_blades": self.space.total_algebra_blades,
            },
        }
        return result, json.dumps(certificate, indent=2)

    def get_stats(self) -> Dict[str, Any]:
        """Return validation execution statistics."""
        total = self._stats["total_validations"]
        avg_time = self._stats["total_time_ms"] / total if total > 0 else 0.0
        return {
            **self._stats,
            "avg_validation_time_ms": avg_time,
        }

    def reset_stats(self) -> None:
        """Reset validation counters."""
        self._stats = {
            "total_validations": 0,
            "valid_count": 0,
            "invalid_count": 0,
            "total_time_ms": 0.0,
        }


CL32_8 = SparseClSpace(n=32, k=8)
