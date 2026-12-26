# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Formal Verification Engine for DAXDA Cl(n,k) Combinatorial Governance
=====================================================================

Two-layer formal verification architecture:
1. Lean 4 Machine-Checked Proofs (`ClProperties.lean`):
   Pure Lean 4 (`Init`-only) proofs of Cl(16,4), Cl(20,4), and Cl(32,8)
   cardinalities, signature decomposition, Pascal's identity, fail-closed
   governance soundness, validation determinism, and Hamming metric laws.
2. Python Implementation & Constraint Consistency Verification:
   - `ConstraintConsistencyProver`: Exact joint satisfiability solver across
     `(allowed_dims, contains_clauses, min_sum, max_sum)` emitting UNSAT proofs
     or constructive SAT witnesses.
   - `CombinatorialPropertyVerifier`: Exhaustive verification of `ClSpace(16,4)`
     and subspaces `Cl(4,2)` / `Cl(8,3)`, bounded/stratified verification of
     `SparseClSpace(32,8)` (10,518,300 states), and tamper-evident SHA-256
     formal verification certificates.
"""

import ast
import hashlib
import json
import math
import numbers
import os
import random
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

import numpy as np

from ..combinatorics.cl_space import ClConfig, ClSpace
from ..combinatorics.constraints import ConstraintSystem
from ..combinatorics.high_dim_space import (
    GeneralizedConstraintSystem,
    SparseClConfig,
    SparseClSpace,
    SparseHyperValidator,
)
from ..validation.validator import HyperValidator, ValidationRequest


_THEOREM_RE = re.compile(r"^\s*theorem\s+([A-Za-z_][A-Za-z0-9_']*)", re.MULTILINE)
_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


@dataclass
class LeanVerificationResult:
    """Outcome of invoking Lean 4 on a formal proof module."""

    available: bool
    lean_version: Optional[str]
    file_path: str
    file_sha256: str
    compiled: bool
    exit_code: Optional[int]
    stdout: str
    stderr: str
    elapsed_ms: float
    theorems_checked: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "lean_version": self.lean_version,
            "file_path": self.file_path,
            "file_sha256": self.file_sha256,
            "compiled": self.compiled,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "elapsed_ms": self.elapsed_ms,
            "theorems_checked": list(self.theorems_checked),
        }


class Lean4Runner:
    """
    Locates a working Lean 4 binary and compiles `ClProperties.lean`.

    Note: `~/.elan/bin/lean` is a shim that exits non-zero when no default
    toolchain is configured, so candidate binaries are probed with `--version`
    before acceptance, falling back to `~/.elan/toolchains/leanprover--lean4-*/bin/lean`.
    """

    DEFAULT_LEAN_FILE = Path(__file__).resolve().parent / "lean" / "ClProperties.lean"

    def __init__(
        self,
        lean_file: Optional[Union[str, Path]] = None,
        timeout_seconds: int = 60,
    ) -> None:
        self.lean_file = Path(lean_file) if lean_file is not None else self.DEFAULT_LEAN_FILE
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _probe_lean(binary_path: str) -> Optional[str]:
        try:
            proc = subprocess.run(
                [binary_path, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

        if proc.returncode != 0:
            return None
        first_line = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
        if "Lean" not in first_line:
            return None
        return first_line

    @staticmethod
    def _toolchain_sort_key(path: Path) -> Tuple[int, int, int, int, int, str]:
        name = path.parent.parent.name
        m = _VERSION_RE.search(name)
        if not m:
            return (0, 0, 0, 0, 0, name)
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        rc = m.group(4)
        is_stable = 1 if rc is None else 0
        rc_num = 0 if rc is None else int(rc)
        return (major, minor, patch, is_stable, rc_num, name)

    @classmethod
    def find_lean_binary(cls) -> Tuple[Optional[str], Optional[str]]:
        """Discover a working Lean 4 binary and return `(path, version_string)`."""
        candidates: List[str] = []

        which_lean = shutil.which("lean")
        if which_lean:
            candidates.append(which_lean)

        elan_home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
        elan_toolchain = os.environ.get("ELAN_TOOLCHAIN")
        if elan_toolchain:
            tc_bin = elan_home / "toolchains" / elan_toolchain / "bin" / "lean"
            if tc_bin.is_file():
                candidates.append(str(tc_bin))

        toolchains_dir = elan_home / "toolchains"
        if toolchains_dir.is_dir():
            tc_bins = sorted(
                toolchains_dir.glob("leanprover--lean4-*/bin/lean"),
                key=cls._toolchain_sort_key,
                reverse=True,
            )
            for tc_bin in tc_bins:
                if tc_bin.is_file():
                    candidates.append(str(tc_bin))

        seen: Set[str] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            version = cls._probe_lean(candidate)
            if version is not None:
                return candidate, version

        return None, None

    def verify(
        self,
        lean_file: Optional[Union[str, Path]] = None,
        timeout: Optional[int] = None,
    ) -> LeanVerificationResult:
        """Compile and type-check the target Lean 4 proof module."""
        target = Path(lean_file) if lean_file is not None else self.lean_file
        effective_timeout = self.timeout_seconds if timeout is None else timeout

        if not target.is_file():
            lean_bin, lean_version = self.find_lean_binary()
            return LeanVerificationResult(
                available=lean_bin is not None,
                lean_version=lean_version,
                file_path=str(target),
                file_sha256="",
                compiled=False,
                exit_code=None,
                stdout="",
                stderr=f"Lean source file not found: {target}",
                elapsed_ms=0.0,
                theorems_checked=[],
            )

        file_sha256 = _sha256_file(target)
        source_text = target.read_text(encoding="utf-8")
        theorems = _THEOREM_RE.findall(source_text)

        lean_bin, lean_version = self.find_lean_binary()
        if lean_bin is None:
            return LeanVerificationResult(
                available=False,
                lean_version=None,
                file_path=str(target),
                file_sha256=file_sha256,
                compiled=False,
                exit_code=None,
                stdout="",
                stderr="Lean 4 binary unavailable (no working lean toolchain found).",
                elapsed_ms=0.0,
                theorems_checked=[],
            )

        start = time.perf_counter()
        try:
            proc = subprocess.run(
                [lean_bin, str(target)],
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                check=False,
            )
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            combined = proc.stdout + "\n" + proc.stderr
            uses_sorry = bool(re.search(r"declaration uses [`'\"]sorry[`'\"]", combined))
            compiled = proc.returncode == 0 and not uses_sorry
            return LeanVerificationResult(
                available=True,
                lean_version=lean_version,
                file_path=str(target),
                file_sha256=file_sha256,
                compiled=compiled,
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                elapsed_ms=elapsed_ms,
                theorems_checked=theorems if compiled else [],
            )
        except subprocess.TimeoutExpired as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return LeanVerificationResult(
                available=True,
                lean_version=lean_version,
                file_path=str(target),
                file_sha256=file_sha256,
                compiled=False,
                exit_code=None,
                stdout=exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
                stderr=f"Lean verification timed out after {effective_timeout}s.",
                elapsed_ms=elapsed_ms,
                theorems_checked=[],
            )


@dataclass
class TheoremProofRecord:
    """Machine-checked or exhaustively verified property record."""

    name: str
    statement: str
    proved: bool
    method: str
    checked_cases: int = 0
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "statement": self.statement,
            "proved": self.proved,
            "method": self.method,
            "checked_cases": self.checked_cases,
            "details": self.details,
        }


@dataclass
class ConsistencyCheckResult:
    """Result of joint static satisfiability proving over dynamic Cl(n,k) constraints."""

    satisfiable: bool
    n: int
    k: int
    witness: Optional[Tuple[int, ...]] = None
    unsat_reason: Optional[str] = None
    min_feasible_sum: Optional[int] = None
    max_feasible_sum: Optional[int] = None
    allowed_dims: Tuple[int, ...] = ()
    contains_clauses: Tuple[Tuple[int, ...], ...] = ()
    checked_clauses: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "satisfiable": self.satisfiable,
            "n": self.n,
            "k": self.k,
            "witness": list(self.witness) if self.witness is not None else None,
            "unsat_reason": self.unsat_reason,
            "min_feasible_sum": self.min_feasible_sum,
            "max_feasible_sum": self.max_feasible_sum,
            "allowed_dims": list(self.allowed_dims),
            "contains_clauses": [list(c) for c in self.contains_clauses],
            "checked_clauses": self.checked_clauses,
        }


class ConstraintConsistencyProver:
    """
    Static joint satisfiability prover over Cl(n,k) hard constraints.

    Checks joint consistency across:
    - `allowed_dims = {0, ..., n - 1} \\ union(excludes)`
    - `contains_clauses` (every clause requires at least one matching index)
    - `min_sum` and `max_sum` bounds
    """

    _NUMPY_INT_NAMES = frozenset(
        {"int8", "int16", "int32", "int64", "intp", "uint8", "uint16", "uint32", "uint64", "uintp", "int_"}
    )
    _NUMPY_FLOAT_NAMES = frozenset({"float16", "float32", "float64", "float_"})

    @staticmethod
    def _is_strict_int(val: Any) -> bool:
        return isinstance(val, (int, numbers.Integral)) and not isinstance(val, (bool, np.bool_))

    @classmethod
    def _safe_eval_condition_ast(cls, node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return cls._safe_eval_condition_ast(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = cls._safe_eval_condition_ast(node.operand)
            if not isinstance(operand, (int, float)) or isinstance(operand, bool):
                raise ValueError(f"Unsupported unary operand in condition: {operand!r}")
            return +operand if isinstance(node.op, ast.UAdd) else -operand
        if isinstance(node, ast.List):
            return [cls._safe_eval_condition_ast(elt) for elt in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(cls._safe_eval_condition_ast(elt) for elt in node.elts)
        if isinstance(node, ast.Set):
            return {cls._safe_eval_condition_ast(elt) for elt in node.elts}
        if isinstance(node, ast.Dict):
            return {
                cls._safe_eval_condition_ast(k): cls._safe_eval_condition_ast(v)
                for k, v in zip(node.keys, node.values)
                if k is not None
            }
        if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if func.value.id in ("np", "numpy"):
                    arg_val = cls._safe_eval_condition_ast(node.args[0])
                    if func.attr in cls._NUMPY_INT_NAMES:
                        return int(arg_val)
                    if func.attr in cls._NUMPY_FLOAT_NAMES:
                        return float(arg_val)
        raise ValueError(f"Unsupported AST node in condition string: {ast.dump(node)}")

    @classmethod
    def _parse_condition_str(cls, expr: str) -> Any:
        try:
            return ast.literal_eval(expr)
        except (ValueError, SyntaxError):
            tree = ast.parse(expr, mode="eval")
            return cls._safe_eval_condition_ast(tree)

    @classmethod
    def _normalize_targets(cls, raw: Any) -> Tuple[int, ...]:
        if isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            items = [raw]
        result: List[int] = []
        for item in items:
            if not cls._is_strict_int(item):
                raise ValueError(f"Constraint index must be int, got {item!r}.")
            result.append(int(item))
        return tuple(sorted(set(result)))

    @classmethod
    def extract_conditions(
        cls, constraint_system: Union[ConstraintSystem, GeneralizedConstraintSystem]
    ) -> List[Dict[str, Any]]:
        """Extract dynamic constraint dictionaries from a constraint system."""
        conditions: List[Dict[str, Any]] = []
        prefix = "Dynamic constraint: "
        for constraint in constraint_system.constraints.values():
            if constraint.severity != "hard":
                continue
            cond = constraint.metadata.get("condition") if constraint.metadata else None
            if isinstance(cond, dict):
                conditions.append(dict(cond))
            elif constraint.description.startswith(prefix):
                parsed = cls._parse_condition_str(constraint.description[len(prefix) :])
                if isinstance(parsed, dict):
                    conditions.append(parsed)
        return conditions

    def check_system(
        self, constraint_system: Union[ConstraintSystem, GeneralizedConstraintSystem]
    ) -> ConsistencyCheckResult:
        """Check joint satisfiability of all hard constraints in a ConstraintSystem."""
        n = constraint_system.space.n
        k = constraint_system.space.k
        conditions = self.extract_conditions(constraint_system)
        res = self.check_conditions(n=n, k=k, conditions=conditions)
        if res.satisfiable and res.witness is not None:
            # Verify the witness also satisfies any custom hard predicates in the system.
            cfg = (
                SparseClConfig(indices=res.witness, n=n)
                if isinstance(constraint_system.space, SparseClSpace)
                else ClConfig(indices=res.witness)
            )
            chk = constraint_system.check_config(cfg)
            if chk.failed:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    witness=None,
                    unsat_reason=f"Constructed witness failed hard predicates: {chk.failed}",
                    min_feasible_sum=res.min_feasible_sum,
                    max_feasible_sum=res.max_feasible_sum,
                    allowed_dims=res.allowed_dims,
                    contains_clauses=res.contains_clauses,
                    checked_clauses=res.checked_clauses,
                )
        return res

    def check_conditions(
        self,
        n: int,
        k: int,
        conditions: Sequence[Dict[str, Any]],
    ) -> ConsistencyCheckResult:
        """
        Prove joint satisfiability across `(allowed_dims, contains_clauses, min_sum, max_sum)`.
        Emits either a constructive sorted k-tuple witness or an explicit UNSAT reason.
        """
        if not self._is_strict_int(n) or not self._is_strict_int(k):
            return ConsistencyCheckResult(
                satisfiable=False, n=0, k=0, unsat_reason="Invalid non-integer (n, k)."
            )
        n = int(n)
        k = int(k)
        if not (1 <= k <= n):
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"Invalid space dimensions Cl({n},{k}): require 1 <= k <= n.",
            )

        excluded: Set[int] = set()
        raw_contains: List[Tuple[int, ...]] = []
        min_sum: Optional[int] = None
        max_sum: Optional[int] = None
        checked_clauses = 0

        for cond in conditions:
            for key, value in cond.items():
                checked_clauses += 1
                if key == "excludes":
                    excluded.update(self._normalize_targets(value))
                elif key == "contains":
                    raw_contains.append(self._normalize_targets(value))
                elif key == "min_sum":
                    if isinstance(value, (bool, np.bool_)):
                        raise ValueError(f"min_sum cannot be bool: {value!r}")
                    val = int(value)
                    min_sum = val if min_sum is None else max(min_sum, val)
                elif key == "max_sum":
                    if isinstance(value, (bool, np.bool_)):
                        raise ValueError(f"max_sum cannot be bool: {value!r}")
                    val = int(value)
                    max_sum = val if max_sum is None else min(max_sum, val)

        allowed_dims = tuple(i for i in range(n) if i not in excluded)
        allowed_set = set(allowed_dims)

        # Filter each contains clause against allowed_dims; empty intersection => UNSAT.
        filtered_contains: List[Tuple[int, ...]] = []
        for clause in raw_contains:
            rem = tuple(sorted(d for d in clause if d in allowed_set))
            if not rem:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"contains clause {list(clause)} has no remaining allowed dimensions (conflict with excludes or bounds).",
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(raw_contains),
                    checked_clauses=checked_clauses,
                )
            filtered_contains.append(rem)

        # Deduplicate and drop subsumed clauses (if A <= B, A implies B).
        unique_clauses = sorted(set(filtered_contains), key=lambda c: (len(c), c))
        minimal_clauses: List[Tuple[int, ...]] = []
        for c in unique_clauses:
            c_set = set(c)
            if not any(set(prev).issubset(c_set) for prev in minimal_clauses):
                minimal_clauses.append(c)

        if len(allowed_dims) < k:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"Insufficient allowed dimensions: {len(allowed_dims)} remaining < k={k}.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        if min_sum is not None and max_sum is not None and min_sum > max_sum:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"Contradictory sum bounds: min_sum={min_sum} > max_sum={max_sum}.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        # Force-include singleton contains clauses first.
        forced: List[int] = []
        forced_set: Set[int] = set()
        remaining_clauses: List[Tuple[int, ...]] = []
        for clause in minimal_clauses:
            if len(clause) == 1:
                dim = clause[0]
                if dim not in forced_set:
                    forced_set.add(dim)
                    forced.append(dim)
        for clause in minimal_clauses:
            if not any(d in forced_set for d in clause):
                remaining_clauses.append(clause)

        if len(forced) > k:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"Singleton contains clauses force {len(forced)} distinct dimensions > k={k}: {sorted(forced)}.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        rem_k = k - len(forced)
        forced_sum = sum(forced)
        rem_allowed = [d for d in allowed_dims if d not in forced_set]

        if len(rem_allowed) < rem_k:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"Insufficient remaining dimensions after forced contains: {len(rem_allowed)} < {rem_k}.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        if rem_k == 0 and remaining_clauses:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason="All k slots consumed by singleton contains clauses; remaining contains clauses cannot be satisfied.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        return self._solve_remaining_exact(
            n=n,
            k=k,
            allowed_dims=allowed_dims,
            minimal_clauses=minimal_clauses,
            forced=sorted(forced),
            forced_sum=forced_sum,
            rem_k=rem_k,
            rem_allowed=rem_allowed,
            remaining_clauses=remaining_clauses,
            min_sum=min_sum,
            max_sum=max_sum,
            checked_clauses=checked_clauses,
        )

    def _solve_remaining_exact(
        self,
        n: int,
        k: int,
        allowed_dims: Tuple[int, ...],
        minimal_clauses: List[Tuple[int, ...]],
        forced: List[int],
        forced_sum: int,
        rem_k: int,
        rem_allowed: List[int],
        remaining_clauses: List[Tuple[int, ...]],
        min_sum: Optional[int],
        max_sum: Optional[int],
        checked_clauses: int,
    ) -> ConsistencyCheckResult:
        m = len(remaining_clauses)

        if rem_k == 0:
            total_sum = forced_sum
            if min_sum is not None and total_sum < min_sum:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"max_feasible_sum={total_sum} < min_sum={min_sum}.",
                    min_feasible_sum=total_sum,
                    max_feasible_sum=total_sum,
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )
            if max_sum is not None and total_sum > max_sum:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"min_feasible_sum={total_sum} > max_sum={max_sum}.",
                    min_feasible_sum=total_sum,
                    max_feasible_sum=total_sum,
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )
            return ConsistencyCheckResult(
                satisfiable=True,
                n=n,
                k=k,
                witness=tuple(forced),
                min_feasible_sum=total_sum,
                max_feasible_sum=total_sum,
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        if m <= 10:
            # Exact bitset DP over (chosen_count, satisfied_clause_mask) -> sum bitset.
            full_mask = (1 << m) - 1
            num_masks = 1 << m
            dim_masks: List[int] = []
            for d in rem_allowed:
                dm = 0
                for j, clause in enumerate(remaining_clauses):
                    if d in clause:
                        dm |= 1 << j
                dim_masks.append(dm)

            # history[step][c][mask] holds achievable sum bitset using rem_allowed[:step]
            dp: List[List[int]] = [[0] * num_masks for _ in range(rem_k + 1)]
            dp[0][0] = 1
            history: List[List[List[int]]] = [[row[:] for row in dp]]

            for d, dm in zip(rem_allowed, dim_masks):
                new_dp = [row[:] for row in dp]
                for c in range(1, rem_k + 1):
                    prev_c = dp[c - 1]
                    dst_c = new_dp[c]
                    for mask in range(num_masks):
                        bs = prev_c[mask]
                        if bs:
                            dst_c[mask | dm] |= bs << d
                dp = new_dp
                history.append([row[:] for row in dp])

            final_bs = dp[rem_k][full_mask]
            if final_bs == 0:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=(
                        f"Joint contains clauses {minimal_clauses} cannot be simultaneously "
                        f"satisfied with k={k} over allowed_dims={list(allowed_dims)}."
                    ),
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )

            lowest_rem = (final_bs & -final_bs).bit_length() - 1
            highest_rem = final_bs.bit_length() - 1
            min_feasible = forced_sum + lowest_rem
            max_feasible = forced_sum + highest_rem

            if min_sum is not None and max_feasible < min_sum:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"max_feasible_sum={max_feasible} < min_sum={min_sum}.",
                    min_feasible_sum=min_feasible,
                    max_feasible_sum=max_feasible,
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )
            if max_sum is not None and min_feasible > max_sum:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"min_feasible_sum={min_feasible} > max_sum={max_sum}.",
                    min_feasible_sum=min_feasible,
                    max_feasible_sum=max_feasible,
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )

            lo = 0 if min_sum is None else max(0, min_sum - forced_sum)
            hi = highest_rem if max_sum is None else min(highest_rem, max_sum - forced_sum)
            target_rem: Optional[int] = None
            if lo <= hi:
                # Find lowest achievable sum in [lo, hi] via masked bit test.
                shifted = final_bs >> lo
                if shifted:
                    offset = (shifted & -shifted).bit_length() - 1
                    candidate = lo + offset
                    if candidate <= hi:
                        target_rem = candidate

            if target_rem is None:
                return ConsistencyCheckResult(
                    satisfiable=False,
                    n=n,
                    k=k,
                    unsat_reason=f"No achievable configuration sum lies in [{min_sum}, {max_sum}].",
                    min_feasible_sum=min_feasible,
                    max_feasible_sum=max_feasible,
                    allowed_dims=allowed_dims,
                    contains_clauses=tuple(minimal_clauses),
                    checked_clauses=checked_clauses,
                )

            # Reconstruct constructive witness backward through DP history.
            picked: List[int] = []
            cur_c = rem_k
            cur_mask = full_mask
            cur_sum = target_rem
            for step in range(len(rem_allowed), 0, -1):
                if cur_c == 0:
                    break
                d = rem_allowed[step - 1]
                dm = dim_masks[step - 1]
                # Check if we can skip d and still reach (cur_c, cur_mask, cur_sum)
                if (history[step - 1][cur_c][cur_mask] >> cur_sum) & 1:
                    continue
                # Otherwise we must pick d from some prev_mask with (prev_mask | dm) == cur_mask
                picked.append(d)
                prev_sum = cur_sum - d
                found_prev = False
                for prev_mask in range(num_masks):
                    if (prev_mask | dm) == cur_mask and (
                        (history[step - 1][cur_c - 1][prev_mask] >> prev_sum) & 1
                    ):
                        cur_mask = prev_mask
                        cur_c -= 1
                        cur_sum = prev_sum
                        found_prev = True
                        break
                if not found_prev:
                    raise RuntimeError("Internal DP witness reconstruction error.")

            witness = tuple(sorted(forced + picked))
            return ConsistencyCheckResult(
                satisfiable=True,
                n=n,
                k=k,
                witness=witness,
                min_feasible_sum=min_feasible,
                max_feasible_sum=max_feasible,
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        # Fallback for > 10 non-singleton contains clauses:
        # Exact branch-and-bound with bitmask suffix reachability, capacity upper-bound,
        # sum-interval pruning, and O(n*k) 1D completion once all clauses are covered.
        full_mask = (1 << m) - 1
        num_rem = len(rem_allowed)
        dim_masks: List[int] = []
        for d in rem_allowed:
            dm = 0
            for j, clause in enumerate(remaining_clauses):
                if d in clause:
                    dm |= 1 << j
            dim_masks.append(dm)

        suffix_or = [0] * (num_rem + 1)
        for i in range(num_rem - 1, -1, -1):
            suffix_or[i] = dim_masks[i] | suffix_or[i + 1]

        if suffix_or[0] != full_mask:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=(
                    f"Joint contains clauses {minimal_clauses} cannot be covered by "
                    f"allowed_dims={list(allowed_dims)}."
                ),
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        # Prefix sums of rem_allowed for O(1) min/max sum bounds.
        prefix_sums = [0] * (num_rem + 1)
        for i, d in enumerate(rem_allowed):
            prefix_sums[i + 1] = prefix_sums[i] + d

        # Precompute suffix_top_k[i][c] = sum of top-c popcounts among dim_masks[i:].
        dim_counts = [dm.bit_count() for dm in dim_masks]
        suffix_top_k: List[List[int]] = [[0] * (rem_k + 1) for _ in range(num_rem + 1)]
        running_top: List[int] = []
        for i in range(num_rem - 1, -1, -1):
            running_top.append(dim_counts[i])
            running_top.sort(reverse=True)
            if len(running_top) > rem_k:
                running_top.pop()
            acc = 0
            row = suffix_top_k[i]
            for c_idx, cnt in enumerate(running_top, start=1):
                acc += cnt
                row[c_idx] = acc

        if suffix_top_k[0][rem_k] < m:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=(
                    f"Remaining k={rem_k} selections can cover at most "
                    f"{suffix_top_k[0][rem_k]} < {m} remaining contains clauses."
                ),
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        def _complete_sum_only(
            start_idx: int, needed: int, cur_sum: int, chosen: List[int]
        ) -> Optional[Tuple[int, ...]]:
            """Exact O(n * needed) bitset completion when all contains clauses are covered."""
            avail = rem_allowed[start_idx:]
            if len(avail) < needed:
                return None
            dp_s = [0] * (needed + 1)
            dp_s[0] = 1
            hist_s = [dp_s[:]]
            for val in avail:
                new_s = dp_s[:]
                for c in range(1, needed + 1):
                    if dp_s[c - 1]:
                        new_s[c] |= dp_s[c - 1] << val
                dp_s = new_s
                hist_s.append(dp_s[:])
            bs = dp_s[needed]
            if bs == 0:
                return None
            lo = 0 if min_sum is None else max(0, min_sum - forced_sum - cur_sum)
            hi = (bs.bit_length() - 1) if max_sum is None else min(bs.bit_length() - 1, max_sum - forced_sum - cur_sum)
            if lo > hi:
                return None
            shifted = bs >> lo
            if not shifted:
                return None
            target = lo + (shifted & -shifted).bit_length() - 1
            if target > hi:
                return None
            picked: List[int] = []
            c_left = needed
            s_left = target
            for step in range(len(avail), 0, -1):
                if c_left == 0:
                    break
                if (hist_s[step - 1][c_left] >> s_left) & 1:
                    continue
                val = avail[step - 1]
                picked.append(val)
                c_left -= 1
                s_left -= val
            return tuple(sorted(forced + chosen + picked))

        def _search(
            idx: int, chosen: List[int], cur_sum: int, satisfied_mask: int
        ) -> Optional[Tuple[int, ...]]:
            chosen_count = len(chosen)
            if chosen_count == rem_k:
                if satisfied_mask != full_mask:
                    return None
                total = forced_sum + cur_sum
                if min_sum is not None and total < min_sum:
                    return None
                if max_sum is not None and total > max_sum:
                    return None
                return tuple(sorted(forced + chosen))

            needed = rem_k - chosen_count
            if num_rem - idx < needed:
                return None

            # Sum bounds pruning using rem_allowed sorted ascending
            min_possible = forced_sum + cur_sum + prefix_sums[idx + needed] - prefix_sums[idx]
            max_possible = forced_sum + cur_sum + prefix_sums[num_rem] - prefix_sums[num_rem - needed]
            if min_sum is not None and max_possible < min_sum:
                return None
            if max_sum is not None and min_possible > max_sum:
                return None

            # Once all contains clauses are covered, finish deterministically in O(n * needed).
            if satisfied_mask == full_mask:
                if (min_sum is None or min_possible >= min_sum) and (
                    max_sum is None or min_possible <= max_sum
                ):
                    return tuple(sorted(forced + chosen + rem_allowed[idx : idx + needed]))
                if (min_sum is None or max_possible >= min_sum) and (
                    max_sum is None or max_possible <= max_sum
                ):
                    return tuple(sorted(forced + chosen + rem_allowed[num_rem - needed :]))
                return _complete_sum_only(idx, needed, cur_sum, chosen)

            # Bitmask suffix reachability pruning
            if (satisfied_mask | suffix_or[idx]) != full_mask:
                return None

            # Remaining-capacity upper-bound pruning (O(1) first, then exact uncovered gain sum)
            uncovered = full_mask ^ satisfied_mask
            uncovered_cnt = uncovered.bit_count()
            if uncovered_cnt > suffix_top_k[idx][needed]:
                return None
            gains = sorted(
                ((dim_masks[j] & uncovered).bit_count() for j in range(idx, num_rem)),
                reverse=True,
            )
            if sum(gains[:needed]) < uncovered_cnt:
                return None

            d = rem_allowed[idx]
            dm = dim_masks[idx]
            must_cover = uncovered & ~suffix_or[idx + 1]
            if must_cover != 0:
                if (dm & must_cover) != must_cover:
                    return None
                return _search(idx + 1, chosen + [d], cur_sum + d, satisfied_mask | dm)

            if (dm & uncovered) != 0:
                res = _search(idx + 1, chosen + [d], cur_sum + d, satisfied_mask | dm)
                if res is not None:
                    return res
                return _search(idx + 1, chosen, cur_sum, satisfied_mask)

            res = _search(idx + 1, chosen, cur_sum, satisfied_mask)
            if res is not None:
                return res
            return _search(idx + 1, chosen + [d], cur_sum + d, satisfied_mask | dm)

        def _optimize_sum(minimize: bool) -> Optional[Tuple[int, Tuple[int, ...]]]:
            """Exact branch-and-bound for min/max feasible sum & witness over remaining_clauses."""
            ord_dims = rem_allowed if minimize else list(reversed(rem_allowed))
            ord_masks = dim_masks if minimize else list(reversed(dim_masks))

            ord_prefix = [0] * (num_rem + 1)
            for i, d in enumerate(ord_dims):
                ord_prefix[i + 1] = ord_prefix[i] + d

            ord_suffix_or = [0] * (num_rem + 1)
            for i in range(num_rem - 1, -1, -1):
                ord_suffix_or[i] = ord_masks[i] | ord_suffix_or[i + 1]

            ord_counts = [dm.bit_count() for dm in ord_masks]
            ord_suffix_top_k: List[List[int]] = [[0] * (rem_k + 1) for _ in range(num_rem + 1)]
            run_top: List[int] = []
            for i in range(num_rem - 1, -1, -1):
                run_top.append(ord_counts[i])
                run_top.sort(reverse=True)
                if len(run_top) > rem_k:
                    run_top.pop()
                acc = 0
                row = ord_suffix_top_k[i]
                for c_idx, cnt in enumerate(run_top, start=1):
                    acc += cnt
                    row[c_idx] = acc

            best_val: Optional[int] = None
            best_witness: Optional[Tuple[int, ...]] = None
            dead_states: Set[Tuple[int, int, int]] = set()

            def _bb(
                idx: int, chosen: List[int], cur_sum: int, satisfied_mask: int
            ) -> bool:
                """Returns False iff (idx, needed, satisfied_mask) is structurally unsatisfiable."""
                nonlocal best_val, best_witness
                chosen_cnt = len(chosen)
                if chosen_cnt == rem_k:
                    if satisfied_mask == full_mask:
                        total = forced_sum + cur_sum
                        if best_val is None or (total < best_val if minimize else total > best_val):
                            best_val = total
                            best_witness = tuple(sorted(forced + chosen))
                        return True
                    return False

                needed = rem_k - chosen_cnt
                if num_rem - idx < needed:
                    return False

                state_key = (idx, needed, satisfied_mask)
                if state_key in dead_states:
                    return False

                bound = forced_sum + cur_sum + ord_prefix[idx + needed] - ord_prefix[idx]
                if best_val is not None:
                    if minimize and bound >= best_val:
                        return True
                    if not minimize and bound <= best_val:
                        return True

                if satisfied_mask == full_mask:
                    best_val = bound
                    best_witness = tuple(sorted(forced + chosen + ord_dims[idx : idx + needed]))
                    return True

                if (satisfied_mask | ord_suffix_or[idx]) != full_mask:
                    dead_states.add(state_key)
                    return False

                uncovered = full_mask ^ satisfied_mask
                uncovered_cnt = uncovered.bit_count()
                if uncovered_cnt > ord_suffix_top_k[idx][needed]:
                    dead_states.add(state_key)
                    return False
                gains = sorted(
                    ((ord_masks[j] & uncovered).bit_count() for j in range(idx, num_rem)),
                    reverse=True,
                )
                if sum(gains[:needed]) < uncovered_cnt:
                    dead_states.add(state_key)
                    return False

                d = ord_dims[idx]
                dm = ord_masks[idx]
                must_cover = uncovered & ~ord_suffix_or[idx + 1]
                if must_cover != 0:
                    if (dm & must_cover) != must_cover:
                        dead_states.add(state_key)
                        return False
                    ok = _bb(idx + 1, chosen + [d], cur_sum + d, satisfied_mask | dm)
                    if not ok:
                        dead_states.add(state_key)
                    return ok

                ok1 = _bb(idx + 1, chosen + [d], cur_sum + d, satisfied_mask | dm)
                ok2 = _bb(idx + 1, chosen, cur_sum, satisfied_mask)
                if not (ok1 or ok2):
                    dead_states.add(state_key)
                    return False
                return True

            _bb(0, [], 0, 0)
            if best_val is None or best_witness is None:
                return None
            return best_val, best_witness

        min_opt = _optimize_sum(minimize=True)
        if min_opt is None:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason="Joint constraint satisfiability search found no valid k-subset.",
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )
        min_feasible, min_witness = min_opt
        max_opt = _optimize_sum(minimize=False)
        assert max_opt is not None
        max_feasible, max_witness = max_opt

        if min_sum is not None and max_feasible < min_sum:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"max_feasible_sum={max_feasible} < min_sum={min_sum}.",
                min_feasible_sum=min_feasible,
                max_feasible_sum=max_feasible,
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )
        if max_sum is not None and min_feasible > max_sum:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"min_feasible_sum={min_feasible} > max_sum={max_sum}.",
                min_feasible_sum=min_feasible,
                max_feasible_sum=max_feasible,
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )

        if (min_sum is None or min_feasible >= min_sum) and (max_sum is None or min_feasible <= max_sum):
            witness: Optional[Tuple[int, ...]] = min_witness
        elif (min_sum is None or max_feasible >= min_sum) and (max_sum is None or max_feasible <= max_sum):
            witness = max_witness
        else:
            witness = _search(0, [], 0, 0)
        if witness is None:
            return ConsistencyCheckResult(
                satisfiable=False,
                n=n,
                k=k,
                unsat_reason=f"No achievable configuration sum lies in [{min_sum}, {max_sum}].",
                min_feasible_sum=min_feasible,
                max_feasible_sum=max_feasible,
                allowed_dims=allowed_dims,
                contains_clauses=tuple(minimal_clauses),
                checked_clauses=checked_clauses,
            )
        return ConsistencyCheckResult(
            satisfiable=True,
            n=n,
            k=k,
            witness=witness,
            min_feasible_sum=min_feasible,
            max_feasible_sum=max_feasible,
            allowed_dims=allowed_dims,
            contains_clauses=tuple(minimal_clauses),
            checked_clauses=checked_clauses,
        )


@dataclass
class FormalVerificationReport:
    """Comprehensive formal verification certificate across Lean 4 and Python layers."""

    proved: bool
    lean_result: LeanVerificationResult
    theorems: List[TheoremProofRecord]
    consistency_checks: List[ConsistencyCheckResult]
    timestamp: str
    certificate_hash: str = ""

    def __post_init__(self) -> None:
        if not self.certificate_hash:
            self.certificate_hash = self.compute_certificate_hash()

    def _certificate_payload(self) -> Dict[str, Any]:
        return {
            "proved": self.proved,
            "lean_result": self.lean_result.to_dict(),
            "theorems": [t.to_dict() for t in self.theorems],
            "consistency_checks": [c.to_dict() for c in self.consistency_checks],
            "timestamp": self.timestamp,
        }

    def compute_certificate_hash(self) -> str:
        return hashlib.sha256(_canonical_json(self._certificate_payload()).encode("utf-8")).hexdigest()

    def verify_certificate(self) -> bool:
        """Verify SHA-256 certificate integrity against report contents."""
        return self.certificate_hash == self.compute_certificate_hash()

    def to_dict(self) -> Dict[str, Any]:
        return {
            **self._certificate_payload(),
            "certificate_hash": self.certificate_hash,
        }


class CombinatorialPropertyVerifier:
    """
    Runs formal verification of Cl(n,k) combinatorial and governance invariants:
    - Lean 4 machine-checked proofs (`ClProperties.lean`)
    - Exhaustive checks on `ClSpace(16,4)` and subspaces `Cl(4,2)`, `Cl(8,3)`
    - Bounded/stratified checks on `SparseClSpace(32,8)` (10,518,300 states)
    - Joint static satisfiability checks via `ConstraintConsistencyProver`
    """

    def __init__(
        self,
        lean_runner: Optional[Lean4Runner] = None,
        consistency_prover: Optional[ConstraintConsistencyProver] = None,
    ) -> None:
        self.lean_runner = lean_runner or Lean4Runner()
        self.consistency_prover = consistency_prover or ConstraintConsistencyProver()

    def verify_cl_space_exhaustive(self, n: int = 16, k: int = 4) -> List[TheoremProofRecord]:
        """Exhaustively verify combinatorial, metric, and validator laws on ClSpace(n,k)."""
        space = ClSpace(n=n, k=k)
        expected_card = math.comb(n, k)
        configs = space.space
        unique_indices = {cfg.indices for cfg in configs}

        card_ok = len(configs) == expected_card and len(unique_indices) == expected_card

        # Bijection + bitmask lookup soundness & completeness
        bijection_ok = True
        for idx, cfg in enumerate(configs):
            if space.get_by_index(idx) != cfg:
                bijection_ok = False
                break
            if space.get_index(cfg) != idx:
                bijection_ok = False
                break
            if space.lookup_by_bitmask(cfg.bitmask) != cfg:
                bijection_ok = False
                break
            if cfg.bitmask.bit_count() != k:
                bijection_ok = False
                break

        # Invalid bitmask rejection
        invalid_mask_ok = (
            space.lookup_by_bitmask(0) is None
            and space.lookup_by_bitmask((1 << (k + 1)) - 1 if k + 1 <= n else (1 << (n + 1)) - 1) is None
            and space.lookup_by_bitmask(1 << n) is None
        )

        # Neighbor degree 1 + k*(n-k) and symmetry
        expected_deg = 1 + k * (n - k)
        neighbor_sets: Dict[Tuple[int, ...], Set[Tuple[int, ...]]] = {}
        neighbors_ok = True
        for cfg in configs:
            nbrs = space.get_neighbors(cfg, distance=1)
            nbr_indices = {c.indices for c in nbrs}
            if len(nbrs) != expected_deg or len(nbr_indices) != expected_deg:
                neighbors_ok = False
                break
            if cfg.indices not in nbr_indices:
                neighbors_ok = False
                break
            if any(space.hamming_distance(cfg, nb) > 1 for nb in nbrs):
                neighbors_ok = False
                break
            neighbor_sets[cfg.indices] = nbr_indices

        if neighbors_ok:
            for a_idx, nbr_set in neighbor_sets.items():
                for b_idx in nbr_set:
                    if a_idx not in neighbor_sets[b_idx]:
                        neighbors_ok = False
                        break
                if not neighbors_ok:
                    break

        # Metric laws: identity, symmetry, triangle inequality
        metric_ok = True
        for cfg in configs:
            if space.hamming_distance(cfg, cfg) != 0:
                metric_ok = False
                break

        if metric_ok:
            if expected_card <= 60:
                triples = [
                    (configs[i], configs[j], configs[m])
                    for i in range(expected_card)
                    for j in range(expected_card)
                    for m in range(expected_card)
                ]
            else:
                rng = random.Random(1000 * n + k)
                triples = [
                    (rng.choice(configs), rng.choice(configs), rng.choice(configs))
                    for _ in range(500)
                ]
            for a, b, c in triples:
                dab = space.hamming_distance(a, b)
                dba = space.hamming_distance(b, a)
                dbc = space.hamming_distance(b, c)
                dac = space.hamming_distance(a, c)
                if dab != dba or dac > dab + dbc:
                    metric_ok = False
                    break

        # Validator completeness, fail-closed soundness, and determinism
        if n == 16 and k == 4:
            validator: Any = HyperValidator(space=space)
        else:
            sparse_sub = SparseClSpace(n=n, k=k)
            validator = SparseHyperValidator(
                space=sparse_sub,
                constraints=GeneralizedConstraintSystem(space=sparse_sub),
            )

        sample_vecs: List[List[float]] = []
        for idx in range(0, expected_card, max(1, expected_card // 20)):
            cfg = configs[idx]
            vec = [0.1] * n
            for rank_pos, dim_i in enumerate(cfg.indices):
                vec[dim_i] = 10.0 - 0.1 * rank_pos
            sample_vecs.append(vec)

        completeness_ok = True
        determinism_ok = True
        for i, vec in enumerate(sample_vecs):
            req1 = ValidationRequest(agent_id="formal_verifier", decision_vector=vec, timestamp=1700000000.0 + i, request_id=f"det_{n}_{k}_{i}")
            req2 = ValidationRequest(agent_id="formal_verifier", decision_vector=vec, timestamp=1700000000.0 + i, request_id=f"det_{n}_{k}_{i}")
            r1 = validator.validate(req1)
            r2 = validator.validate(req2)
            if not r1.is_valid or r1.config is None:
                completeness_ok = False
                break
            if r1.is_valid != r2.is_valid or r1.config.indices != r2.config.indices or r1.cert_hash != r2.cert_hash:
                determinism_ok = False
                break

        malformed_vectors: List[Any] = [
            [0.5] * max(1, n - 1),
            [0.5] * (n + 1),
            [float("nan")] + [0.5] * (n - 1),
            [float("inf")] + [0.5] * (n - 1),
            [float("-inf")] + [0.5] * (n - 1),
        ]
        soundness_ok = True
        for j, bad_vec in enumerate(malformed_vectors):
            bad_req = ValidationRequest(agent_id="formal_verifier", decision_vector=bad_vec, timestamp=1700000100.0 + j, request_id=f"bad_{n}_{k}_{j}")
            bad_res = validator.validate(bad_req)
            if bad_res.is_valid:
                soundness_ok = False
                break

        # Hard constraint failure must also fail closed
        if soundness_ok:
            if isinstance(validator, HyperValidator):
                c_sys: Any = ConstraintSystem(space=space)
            else:
                c_sys = GeneralizedConstraintSystem(space=validator.space)
            c_sys.add_dynamic_constraint("exclude_all_first", {"excludes": list(range(k))})
            if isinstance(validator, HyperValidator):
                strict_val: Any = HyperValidator(space=space, constraints=c_sys)
            else:
                strict_val = SparseHyperValidator(space=validator.space, constraints=c_sys)
            blocked_vec = [10.0 if d < k else 0.1 for d in range(n)]
            blocked_res = strict_val.validate(
                ValidationRequest(agent_id="formal_verifier", decision_vector=blocked_vec, timestamp=1700000200.0)
            )
            if blocked_res.is_valid:
                soundness_ok = False

        prefix = f"cl_{n}_{k}"
        return [
            TheoremProofRecord(
                name=f"{prefix}_cardinality",
                statement=f"|Cl({n},{k})| = C({n},{k}) = {expected_card}",
                proved=card_ok,
                method="exhaustive",
                checked_cases=len(configs),
            ),
            TheoremProofRecord(
                name=f"{prefix}_bijection_and_bitmask",
                statement=f"Index<->Config<->Bitmask bijection is sound and complete on Cl({n},{k})",
                proved=bijection_ok and invalid_mask_ok,
                method="exhaustive",
                checked_cases=expected_card + 3,
            ),
            TheoremProofRecord(
                name=f"{prefix}_neighbor_degree_and_symmetry",
                statement=f"Distance-1 neighborhoods have exact degree {expected_deg} and are symmetric on Cl({n},{k})",
                proved=neighbors_ok,
                method="exhaustive",
                checked_cases=expected_card,
            ),
            TheoremProofRecord(
                name=f"{prefix}_hamming_metric_axioms",
                statement=f"Hamming distance satisfies identity, symmetry, and triangle inequality on Cl({n},{k})",
                proved=metric_ok,
                method="exhaustive" if expected_card <= 60 else "exhaustive_identity_and_sampled_triples",
                checked_cases=expected_card,
            ),
            TheoremProofRecord(
                name=f"{prefix}_validator_soundness_completeness_determinism",
                statement=f"Validator on Cl({n},{k}) is complete, fail-closed sound, and deterministic",
                proved=completeness_ok and soundness_ok and determinism_ok,
                method="exhaustive_sample_and_adversarial",
                checked_cases=len(sample_vecs) + len(malformed_vectors) + 1,
            ),
        ]

    def verify_sparse_space_bounded(
        self, n: int = 32, k: int = 8, sample_size: int = 256, seed: int = 42
    ) -> List[TheoremProofRecord]:
        """Verify SparseClSpace(n,k) invariants via boundary + deterministic stratified checks."""
        space = SparseClSpace(n=n, k=k)
        expected_card = math.comb(n, k)
        expected_blades = 1 << (n + k)

        card_ok = space.size == expected_card and space.total_algebra_blades == expected_blades

        boundary_ranks = sorted(
            {
                0,
                1,
                2,
                expected_card // 2 - 1,
                expected_card // 2,
                expected_card - 2,
                expected_card - 1,
            }
        )
        rng = random.Random(seed)
        strata = max(1, sample_size)
        stratified_ranks: List[int] = list(boundary_ranks)
        step = max(1, expected_card // strata)
        for s in range(strata):
            lo = s * step
            hi = min(expected_card, (s + 1) * step)
            if lo < hi:
                stratified_ranks.append(rng.randrange(lo, hi))
        stratified_ranks = sorted(set(stratified_ranks))

        bijection_ok = True
        sampled_configs: List[SparseClConfig] = []
        for r in stratified_ranks:
            cfg = space.get_by_index(r)
            if cfg is None:
                bijection_ok = False
                break
            if space.get_index(cfg) != r:
                bijection_ok = False
                break
            if space.unrank_index(space.rank_indices(cfg.indices, n, k), n, k) != cfg.indices:
                bijection_ok = False
                break
            if space.lookup_by_bitmask(cfg.bitmask) != cfg or cfg.bitmask.bit_count() != k:
                bijection_ok = False
                break
            sampled_configs.append(cfg)

        invalid_ok = (
            space.get_by_index(-1) is None
            and space.get_by_index(expected_card) is None
            and space.lookup_by_bitmask(0) is None
            and space.lookup_by_bitmask(1 << n) is None
        )

        # Neighbor degree 1 + k*(n-k) and symmetry on boundary + sampled subset
        expected_deg = 1 + k * (n - k)
        neighbors_ok = True
        neighbor_check_configs = sampled_configs[: min(32, len(sampled_configs))]
        for cfg in neighbor_check_configs:
            nbrs = space.get_neighbors(cfg, distance=1)
            if len(nbrs) != expected_deg or len({c.indices for c in nbrs}) != expected_deg:
                neighbors_ok = False
                break
            if cfg not in nbrs:
                neighbors_ok = False
                break
            for nb in nbrs[: min(16, len(nbrs))]:
                if space.hamming_distance(cfg, nb) > 1:
                    neighbors_ok = False
                    break
                if cfg not in space.get_neighbors(nb, distance=1):
                    neighbors_ok = False
                    break
            if not neighbors_ok:
                break

        # Metric laws on sampled triples
        metric_ok = True
        for i in range(min(100, len(sampled_configs))):
            a = sampled_configs[i]
            b = sampled_configs[(i * 7 + 1) % len(sampled_configs)]
            c = sampled_configs[(i * 13 + 2) % len(sampled_configs)]
            if space.hamming_distance(a, a) != 0:
                metric_ok = False
                break
            dab = space.hamming_distance(a, b)
            dba = space.hamming_distance(b, a)
            dbc = space.hamming_distance(b, c)
            dac = space.hamming_distance(a, c)
            if dab != dba or dac > dab + dbc:
                metric_ok = False
                break

        # OOM guard + SparseHyperValidator soundness & determinism
        constraints = GeneralizedConstraintSystem(space=space)
        oom_guard_ok = False
        try:
            constraints.validate_all()
        except ValueError:
            oom_guard_ok = True

        validator = SparseHyperValidator(space=space, constraints=constraints)
        valid_vec = [float(i) for i in range(n)]
        req1 = ValidationRequest(agent_id="sparse_verifier", decision_vector=valid_vec, timestamp=1700001000.0, request_id="sparse_det_1")
        req2 = ValidationRequest(agent_id="sparse_verifier", decision_vector=valid_vec, timestamp=1700001000.0, request_id="sparse_det_1")
        res1 = validator.validate(req1)
        res2 = validator.validate(req2)
        val_ok = (
            res1.is_valid
            and res1.config is not None
            and res1.config.indices == tuple(range(n - k, n))
            and res1.cert_hash == res2.cert_hash
            and res1.config.indices == res2.config.indices
        )
        for bad_vec in ([0.1] * (n - 1), [float("nan")] + [0.1] * (n - 1), [True] + [0.1] * (n - 1)):
            bad_res = validator.validate(
                ValidationRequest(agent_id="sparse_verifier", decision_vector=bad_vec, timestamp=1700001001.0)
            )
            if bad_res.is_valid:
                val_ok = False
                break

        prefix = f"sparse_cl_{n}_{k}"
        return [
            TheoremProofRecord(
                name=f"{prefix}_cardinality",
                statement=f"|SparseClSpace({n},{k})| = C({n},{k}) = {expected_card}, blades = 2^{n + k}",
                proved=card_ok,
                method="exact_closed_form",
                checked_cases=1,
            ),
            TheoremProofRecord(
                name=f"{prefix}_rank_unrank_and_bitmask",
                statement=f"Boundary + stratified rank<->unrank<->bitmask bijection holds on Cl({n},{k})",
                proved=bijection_ok and invalid_ok,
                method="stratified_bounded",
                checked_cases=len(stratified_ranks) + 4,
            ),
            TheoremProofRecord(
                name=f"{prefix}_neighbor_degree_and_metric",
                statement=f"Neighbor degree {expected_deg}, symmetry, and Hamming metric axioms hold on Cl({n},{k})",
                proved=neighbors_ok and metric_ok,
                method="stratified_bounded",
                checked_cases=len(neighbor_check_configs),
            ),
            TheoremProofRecord(
                name=f"{prefix}_oom_guard_and_fail_closed_validator",
                statement=f"OOM guard, fail-closed soundness, and determinism hold for SparseHyperValidator({n},{k})",
                proved=oom_guard_ok and val_ok,
                method="bounded_adversarial",
                checked_cases=5,
            ),
        ]

    def verify_all(
        self,
        require_lean: bool = True,
        sparse_sample_size: int = 256,
    ) -> FormalVerificationReport:
        """Execute full two-layer formal verification and issue SHA-256 certificate."""
        lean_result = self.lean_runner.verify()

        theorems: List[TheoremProofRecord] = []
        for thm_name in lean_result.theorems_checked:
            theorems.append(
                TheoremProofRecord(
                    name=f"lean4_{thm_name}",
                    statement=f"Lean 4 machine-checked theorem `{thm_name}` in ClProperties.lean",
                    proved=lean_result.compiled,
                    method="lean4",
                    checked_cases=1,
                    details={"file_sha256": lean_result.file_sha256},
                )
            )

        if not lean_result.compiled:
            theorems.append(
                TheoremProofRecord(
                    name="lean4_module_verification",
                    statement="Lean 4 ClProperties.lean compilation",
                    proved=False,
                    method="lean4",
                    checked_cases=0,
                    details={"stderr": lean_result.stderr, "available": lean_result.available},
                )
            )

        theorems.extend(self.verify_cl_space_exhaustive(16, 4))
        theorems.extend(self.verify_cl_space_exhaustive(4, 2))
        theorems.extend(self.verify_cl_space_exhaustive(8, 3))
        theorems.extend(self.verify_sparse_space_bounded(32, 8, sample_size=sparse_sample_size))

        # Joint constraint consistency checks (SAT + canonical UNSAT cases)
        default_16_4 = self.consistency_prover.check_system(ConstraintSystem(ClSpace(16, 4)))
        default_32_8 = self.consistency_prover.check_system(
            GeneralizedConstraintSystem(SparseClSpace(32, 8))
        )

        sat_sys = ConstraintSystem(ClSpace(16, 4))
        sat_sys.add_dynamic_constraint("req_high", {"contains": [10, 11], "min_sum": 30})
        sat_sys.add_dynamic_constraint("no_top", {"excludes": [14, 15]})
        sat_check = self.consistency_prover.check_system(sat_sys)

        unsat_sum_sys = ConstraintSystem(ClSpace(16, 4))
        unsat_sum_sys.add_dynamic_constraint("block_top4", {"excludes": [12, 13, 14, 15]})
        unsat_sum_sys.add_dynamic_constraint("force_sum45", {"min_sum": 45})
        unsat_sum_check = self.consistency_prover.check_system(unsat_sum_sys)

        unsat_conflict_sys = ConstraintSystem(ClSpace(16, 4))
        unsat_conflict_sys.add_dynamic_constraint("need_12", {"contains": [12]})
        unsat_conflict_sys.add_dynamic_constraint("ban_12", {"excludes": [12]})
        unsat_conflict_check = self.consistency_prover.check_system(unsat_conflict_sys)

        consistency_checks = [
            default_16_4,
            default_32_8,
            sat_check,
            unsat_sum_check,
            unsat_conflict_check,
        ]
        consistency_ok = (
            default_16_4.satisfiable
            and default_32_8.satisfiable
            and sat_check.satisfiable
            and (not unsat_sum_check.satisfiable)
            and (not unsat_conflict_check.satisfiable)
        )
        theorems.append(
            TheoremProofRecord(
                name="constraint_joint_consistency_prover",
                statement="Joint satisfiability prover detects SAT witnesses and UNSAT conflicts",
                proved=consistency_ok,
                method="symbolic_sat",
                checked_cases=len(consistency_checks),
            )
        )

        lean_ok = lean_result.compiled if require_lean else ((not lean_result.available) or lean_result.compiled)
        proved = lean_ok and all(t.proved for t in theorems) and consistency_ok

        return FormalVerificationReport(
            proved=proved,
            lean_result=lean_result,
            theorems=theorems,
            consistency_checks=consistency_checks,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
