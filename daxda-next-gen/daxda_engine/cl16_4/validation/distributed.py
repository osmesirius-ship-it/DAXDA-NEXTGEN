# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Distributed Cl(n,k) Governance Validation Across Nodes
======================================================

Provides distributed combinatorial space partitioning, deterministic Rendezvous
(HRW) SHA-256 routing, quorum consensus validation, Byzantine/offline fault
tolerance, and parallel shard sweeps across multiple nodes.

Supported transports:
- InProcessClusterTransport: deterministic local workers with fault-injection hooks
- MultiprocessClusterTransport: macOS-safe `spawn` process pool using plain
  picklable primitives and explicit lifecycle cleanup
- TcpNodeServer + TcpClusterTransport: loopback TCP JSON-RPC with 4-byte
  length-prefixed framing, bounded frame size, and pre-dispatch HMAC-SHA256
  authentication (`hmac.compare_digest`)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import hmac
import json
import math
import multiprocessing
import os
import socket
import socketserver
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from ..combinatorics.cl_space import ClConfig
from ..combinatorics.constraints import ConstraintResult
from ..combinatorics.high_dim_space import (
    GeneralizedConstraintSystem,
    SparseClConfig,
    SparseClSpace,
    SparseHyperValidator,
)
from .validator import ValidationRequest, ValidationResult


DEFAULT_MAX_FRAME_BYTES = 1_048_576  # 1 MiB
HMAC_TAG_BYTES = 32


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class NodeStatus(Enum):
    """Operational status of a cluster node."""

    ONLINE = "online"
    DEGRADED = "degraded"
    OFFLINE = "offline"


@dataclass
class ClusterNodeInfo:
    """Metadata describing a single node in the distributed Cl(n,k) cluster."""

    node_id: str
    host: str = "127.0.0.1"
    port: Optional[int] = None
    status: NodeStatus = NodeStatus.ONLINE
    shard_id: int = 0
    weight: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.node_id, str) or not self.node_id:
            raise ValueError("node_id must be a non-empty string.")
        if not isinstance(self.status, NodeStatus):
            raise ValueError(f"status must be a NodeStatus, got {self.status!r}.")
        if not _is_strict_int(self.shard_id) or self.shard_id < 0:
            raise ValueError(f"shard_id must be a non-negative int, got {self.shard_id!r}.")
        if self.weight <= 0.0 or not math.isfinite(self.weight):
            raise ValueError(f"weight must be positive finite float, got {self.weight!r}.")


@dataclass(frozen=True)
class ShardRange:
    """Half-open lexicographic rank partition [start_rank, end_rank)."""

    shard_id: int
    start_rank: int
    end_rank: int

    def __post_init__(self) -> None:
        if not _is_strict_int(self.shard_id) or self.shard_id < 0:
            raise ValueError(f"shard_id must be >= 0, got {self.shard_id!r}.")
        if not _is_strict_int(self.start_rank) or self.start_rank < 0:
            raise ValueError(f"start_rank must be >= 0, got {self.start_rank!r}.")
        if not _is_strict_int(self.end_rank) or self.end_rank < self.start_rank:
            raise ValueError(
                f"end_rank ({self.end_rank!r}) must be >= start_rank ({self.start_rank!r})."
            )

    @property
    def size(self) -> int:
        return self.end_rank - self.start_rank


class ClSpacePartitioner:
    """Exact rank-space partitioner and deterministic HRW SHA-256 router."""

    @staticmethod
    def partition_ranks(
        n: int,
        k: int,
        num_shards: int,
        max_rank_limit: Optional[int] = None,
    ) -> List[ShardRange]:
        """
        Partition [0, C(n, k)) (or [0, min(C(n, k), max_rank_limit))) into
        `num_shards` contiguous, disjoint half-open ShardRange slices.
        """
        if not _is_strict_int(n) or not _is_strict_int(k) or not (1 <= k <= n):
            raise ValueError(f"Invalid Cl(n,k) parameters: n={n!r}, k={k!r}.")
        if not _is_strict_int(num_shards) or num_shards < 1:
            raise ValueError(f"num_shards must be an int >= 1, got {num_shards!r}.")

        total = math.comb(n, k)
        if max_rank_limit is not None:
            if not _is_strict_int(max_rank_limit) or max_rank_limit < 0:
                raise ValueError(
                    f"max_rank_limit must be None or non-negative int, got {max_rank_limit!r}."
                )
            total = min(total, max_rank_limit)

        base, rem = divmod(total, num_shards)
        shards: List[ShardRange] = []
        cursor = 0
        for shard_id in range(num_shards):
            span = base + (1 if shard_id < rem else 0)
            shards.append(
                ShardRange(
                    shard_id=shard_id,
                    start_rank=cursor,
                    end_rank=cursor + span,
                )
            )
            cursor += span
        return shards

    @staticmethod
    def route_key(
        key: str,
        node_ids: Sequence[str],
        replication_factor: int = 1,
    ) -> List[str]:
        """
        Deterministic Rendezvous (Highest Random Weight / HRW) hashing using SHA-256.
        Returns `replication_factor` distinct node IDs ordered primary-first.
        """
        if not isinstance(key, str):
            raise ValueError("key must be a string.")
        if not node_ids:
            raise ValueError("node_ids must be non-empty.")

        unique_nodes = list(dict.fromkeys(node_ids))
        if len(unique_nodes) != len(node_ids):
            raise ValueError("node_ids must not contain duplicates.")
        if not _is_strict_int(replication_factor) or not (
            1 <= replication_factor <= len(unique_nodes)
        ):
            raise ValueError(
                f"replication_factor={replication_factor!r} must satisfy "
                f"1 <= replication_factor <= {len(unique_nodes)}."
            )

        scored: List[Tuple[bytes, str]] = []
        for nid in unique_nodes:
            digest = hashlib.sha256(f"{key}\x00{nid}".encode("utf-8")).digest()
            scored.append((digest, nid))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [nid for _, nid in scored[:replication_factor]]


@dataclass
class ShardSweepResult:
    """Result of sweeping a single ShardRange on one cluster node."""

    shard_id: int
    node_id: str
    start_rank: int
    end_rank: int
    checked_count: int
    valid_count: int
    invalid_count: int
    receipt_hash: str
    elapsed_ms: float
    succeeded: bool = True
    error: Optional[str] = None


@dataclass
class DistributedValidationResult:
    """Quorum-aggregated validation outcome across distributed replicas."""

    request_id: str
    is_valid: bool
    config: Optional[Union[ClConfig, SparseClConfig]]
    cert_hash: str
    quorum_reached: bool
    quorum_required: int
    agreeing_nodes: List[str]
    participating_nodes: List[str]
    failed_nodes: List[str]
    divergent_nodes: List[str]
    failed: List[str]
    validation_time_ms: float
    timestamp: str
    consensus_result: Optional[ValidationResult] = None


@dataclass
class DistributedSweepReport:
    """Aggregated report across all distributed Cl(n,k) shard sweeps."""

    n: int
    k: int
    total_space_size: int
    expected_checked_count: int
    total_checked_count: int
    total_valid_count: int
    total_invalid_count: int
    shards: List[ShardSweepResult]
    merkle_root: str
    elapsed_ms: float
    all_shards_succeeded: bool


def _compute_merkle_root(hex_digests: Sequence[str]) -> str:
    """Compute a deterministic binary SHA-256 Merkle root from leaf hex digests."""
    if not hex_digests:
        return hashlib.sha256(b"").hexdigest()

    level: List[bytes] = [
        hashlib.sha256(f"leaf:{d}".encode("utf-8")).digest() for d in hex_digests
    ]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: List[bytes] = []
        for idx in range(0, len(level), 2):
            next_level.append(
                hashlib.sha256(b"node:" + level[idx] + level[idx + 1]).digest()
            )
        level = next_level
    return level[0].hex()


def _build_local_validator(
    n: int,
    k: int,
    dynamic_constraints: Optional[Sequence[Dict[str, Any]]] = None,
) -> SparseHyperValidator:
    space = SparseClSpace(n=n, k=k)
    constraints = GeneralizedConstraintSystem(space=space)
    if dynamic_constraints is not None:
        if not isinstance(dynamic_constraints, (list, tuple)):
            raise TypeError("dynamic_constraints must be a list or tuple.")
        for idx, spec in enumerate(dynamic_constraints):
            if not isinstance(spec, dict):
                raise TypeError(f"dynamic_constraints[{idx}] must be a dict.")
            name = str(spec.get("name") or f"dynamic_{idx}")
            condition = spec.get("condition", spec)
            if not isinstance(condition, dict):
                raise TypeError(f"dynamic_constraints[{idx}] condition must be a dict.")
            clean_cond = {
                ck: cv
                for ck, cv in condition.items()
                if ck in ("min_sum", "max_sum", "contains", "excludes")
            }
            constraints.add_dynamic_constraint(name, clean_cond)
    return SparseHyperValidator(space=space, constraints=constraints)


def _validation_result_to_payload(result: ValidationResult) -> Dict[str, Any]:
    return {
        "request_id": result.request_id,
        "config_indices": list(result.config.indices) if result.config is not None else None,
        "config_n": getattr(result.config, "n", None) if result.config is not None else None,
        "is_valid": bool(result.is_valid),
        "passed": list(result.constraints.passed),
        "failed": list(result.constraints.failed),
        "soft_failed": list(result.constraints.soft_failed),
        "score": float(result.constraints.score),
        "validation_time_ms": float(result.validation_time_ms),
        "timestamp": result.timestamp,
        "cert_hash": result.cert_hash,
    }


def _payload_to_validation_result(payload: Dict[str, Any], n: int) -> ValidationResult:
    raw_indices = payload["config_indices"]
    cfg: Optional[SparseClConfig] = None
    if raw_indices is not None:
        cfg_n = payload.get("config_n") or n
        cfg = SparseClConfig(indices=tuple(int(x) for x in raw_indices), n=int(cfg_n))

    c_res = ConstraintResult(
        config=cfg,  # type: ignore[arg-type]
        passed=list(payload["passed"]),
        failed=list(payload["failed"]),
        soft_failed=list(payload["soft_failed"]),
        score=float(payload["score"]),
    )
    res = ValidationResult(
        request_id=str(payload["request_id"]),
        config=cfg,  # type: ignore[arg-type]
        is_valid=bool(payload["is_valid"]),
        constraints=c_res,
        validation_time_ms=float(payload["validation_time_ms"]),
        timestamp=str(payload["timestamp"]),
    )
    # Preserve remote/Byzantine cert_hash verbatim if overridden
    if "cert_hash" in payload and payload["cert_hash"]:
        res.cert_hash = str(payload["cert_hash"])
    return res


def _execute_shard_sweep_local(
    node_id: str,
    n: int,
    k: int,
    shard_id: int,
    start_rank: int,
    end_rank: int,
    dynamic_constraints: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    validator = _build_local_validator(n=n, k=k, dynamic_constraints=dynamic_constraints)
    checked = 0
    valid = 0
    invalid = 0
    hasher = hashlib.sha256()
    hasher.update(f"{n}:{k}:{shard_id}:{start_rank}:{end_rank}|".encode("utf-8"))

    for cfg in validator.space.iter_range(start_rank=start_rank, stop_rank=end_rank):
        c_res = validator.constraints.check_config(cfg)
        checked += 1
        ok = not c_res.failed
        if ok:
            valid += 1
        else:
            invalid += 1
        hasher.update(f"{cfg.indices}:{1 if ok else 0};".encode("utf-8"))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "shard_id": shard_id,
        "node_id": node_id,
        "start_rank": start_rank,
        "end_rank": end_rank,
        "checked_count": checked,
        "valid_count": valid,
        "invalid_count": invalid,
        "receipt_hash": hasher.hexdigest(),
        "elapsed_ms": elapsed_ms,
        "succeeded": True,
        "error": None,
    }


def _mp_validate_worker(
    n: int,
    k: int,
    dynamic_constraints: List[Dict[str, Any]],
    request_id: str,
    agent_id: str,
    decision_vector: List[float],
    timestamp: float,
) -> Dict[str, Any]:
    """Top-level spawn-safe worker accepting and returning only picklable primitives."""
    validator = _build_local_validator(n=n, k=k, dynamic_constraints=dynamic_constraints)
    req = ValidationRequest(
        agent_id=agent_id,
        decision_vector=list(decision_vector),
        timestamp=float(timestamp),
        request_id=request_id,
    )
    res = validator.validate(req)
    return _validation_result_to_payload(res)


def _mp_sweep_worker(
    node_id: str,
    n: int,
    k: int,
    shard_id: int,
    start_rank: int,
    end_rank: int,
    dynamic_constraints: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Top-level spawn-safe shard sweep worker using only picklable primitives."""
    return _execute_shard_sweep_local(
        node_id=node_id,
        n=n,
        k=k,
        shard_id=shard_id,
        start_rank=start_rank,
        end_rank=end_rank,
        dynamic_constraints=dynamic_constraints,
    )


class DistributedNodeTransport(ABC):
    """Abstract node RPC transport for distributed Cl(n,k) validation and sweeps."""

    @abstractmethod
    def validate_on_node(
        self,
        node_id: str,
        request: ValidationRequest,
        n: int,
        k: int,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ValidationResult:
        """Execute validation of `request` on target `node_id`."""

    @abstractmethod
    def sweep_shard_on_node(
        self,
        node_id: str,
        n: int,
        k: int,
        shard: ShardRange,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ShardSweepResult:
        """Execute combinatorial sweep over `shard` on target `node_id`."""

    @abstractmethod
    def health_check(self, node_id: str) -> bool:
        """Return True if `node_id` is reachable and healthy."""

    def shutdown(self) -> None:
        """Release transport resources if any."""


class InProcessClusterTransport(DistributedNodeTransport):
    """
    Deterministic in-process node transport with offline and Byzantine fault injection.
    """

    def __init__(self, nodes: Optional[Sequence[ClusterNodeInfo]] = None) -> None:
        self._lock = threading.Lock()
        self._statuses: Dict[str, NodeStatus] = {}
        self._byzantine_faults: Dict[str, Dict[str, Any]] = {}
        if nodes:
            for node in nodes:
                self._statuses[node.node_id] = node.status

    def register_node(self, node: ClusterNodeInfo) -> None:
        with self._lock:
            self._statuses.setdefault(node.node_id, node.status)

    def set_node_offline(self, node_id: str) -> None:
        with self._lock:
            self._statuses[node_id] = NodeStatus.OFFLINE

    def set_node_online(self, node_id: str) -> None:
        with self._lock:
            self._statuses[node_id] = NodeStatus.ONLINE

    def set_node_status(self, node_id: str, status: NodeStatus) -> None:
        with self._lock:
            self._statuses[node_id] = status

    def inject_byzantine_response(
        self,
        node_id: str,
        forced_is_valid: Optional[bool] = None,
        forced_indices: Optional[Tuple[int, ...]] = None,
        forced_cert_hash: Optional[str] = None,
        corrupt_receipt: bool = False,
    ) -> None:
        with self._lock:
            self._byzantine_faults[node_id] = {
                "forced_is_valid": forced_is_valid,
                "forced_indices": forced_indices,
                "forced_cert_hash": forced_cert_hash,
                "corrupt_receipt": corrupt_receipt,
            }

    def clear_byzantine_response(self, node_id: str) -> None:
        with self._lock:
            self._byzantine_faults.pop(node_id, None)

    def health_check(self, node_id: str) -> bool:
        with self._lock:
            status = self._statuses.get(node_id, NodeStatus.ONLINE)
            return status != NodeStatus.OFFLINE

    def validate_on_node(
        self,
        node_id: str,
        request: ValidationRequest,
        n: int,
        k: int,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ValidationResult:
        with self._lock:
            status = self._statuses.get(node_id, NodeStatus.ONLINE)
            fault = dict(self._byzantine_faults.get(node_id, {}))

        if status == NodeStatus.OFFLINE:
            raise ConnectionError(f"Node '{node_id}' is offline.")

        validator = _build_local_validator(n=n, k=k, dynamic_constraints=dynamic_constraints)
        result = validator.validate(request)

        if fault:
            forged_cfg = result.config
            if fault.get("forced_indices") is not None:
                forged_cfg = SparseClConfig(
                    indices=tuple(fault["forced_indices"]),
                    n=n,
                )
            forged_valid = (
                bool(fault["forced_is_valid"])
                if fault.get("forced_is_valid") is not None
                else result.is_valid
            )
            forged_res = ValidationResult(
                request_id=result.request_id,
                config=forged_cfg,  # type: ignore[arg-type]
                is_valid=forged_valid,
                constraints=result.constraints,
                validation_time_ms=result.validation_time_ms,
                timestamp=result.timestamp,
            )
            if fault.get("forced_cert_hash") is not None:
                forged_res.cert_hash = str(fault["forced_cert_hash"])
            return forged_res

        return result

    def sweep_shard_on_node(
        self,
        node_id: str,
        n: int,
        k: int,
        shard: ShardRange,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ShardSweepResult:
        with self._lock:
            status = self._statuses.get(node_id, NodeStatus.ONLINE)
            fault = dict(self._byzantine_faults.get(node_id, {}))

        if status == NodeStatus.OFFLINE:
            raise ConnectionError(f"Node '{node_id}' is offline.")

        raw = _execute_shard_sweep_local(
            node_id=node_id,
            n=n,
            k=k,
            shard_id=shard.shard_id,
            start_rank=shard.start_rank,
            end_rank=shard.end_rank,
            dynamic_constraints=dynamic_constraints,
        )
        if fault.get("corrupt_receipt"):
            raw["receipt_hash"] = "0" * 64
        return ShardSweepResult(**raw)


class MultiprocessClusterTransport(DistributedNodeTransport):
    """
    Process-based transport backed by `multiprocessing.get_context("spawn")`.

    All worker arguments and return values are plain picklable primitives so
    spawned child processes never serialize closures or unpicklable objects.
    """

    def __init__(
        self,
        nodes: Optional[Sequence[ClusterNodeInfo]] = None,
        max_workers: Optional[int] = None,
    ) -> None:
        if max_workers is not None and (not _is_strict_int(max_workers) or max_workers < 1):
            raise ValueError(f"max_workers must be >= 1, got {max_workers!r}.")

        self._statuses: Dict[str, NodeStatus] = {}
        if nodes:
            for node in nodes:
                self._statuses[node.node_id] = node.status

        workers = max_workers or max(1, min(len(self._statuses) or 2, os.cpu_count() or 2))
        self._mp_context = multiprocessing.get_context("spawn")
        self._executor: Optional[ProcessPoolExecutor] = ProcessPoolExecutor(
            max_workers=workers,
            mp_context=self._mp_context,
        )
        self._submit_lock = threading.Lock()
        self._closed = False

    def __enter__(self) -> "MultiprocessClusterTransport":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()

    def set_node_status(self, node_id: str, status: NodeStatus) -> None:
        self._statuses[node_id] = status

    def health_check(self, node_id: str) -> bool:
        if self._closed or self._executor is None:
            return False
        return self._statuses.get(node_id, NodeStatus.ONLINE) != NodeStatus.OFFLINE

    def validate_on_node(
        self,
        node_id: str,
        request: ValidationRequest,
        n: int,
        k: int,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ValidationResult:
        if self._closed or self._executor is None:
            raise RuntimeError("MultiprocessClusterTransport has been shut down.")
        if self._statuses.get(node_id, NodeStatus.ONLINE) == NodeStatus.OFFLINE:
            raise ConnectionError(f"Node '{node_id}' is offline.")

        constraints_prim: List[Dict[str, Any]] = [
            dict(c) for c in (dynamic_constraints or [])
        ]
        vec_prim: List[float] = [float(x) if not isinstance(x, bool) else float("nan") for x in request.decision_vector]
        ts = float(request.timestamp) if request.timestamp else time.time()

        with self._submit_lock:
            if self._closed or self._executor is None:
                raise RuntimeError("MultiprocessClusterTransport has been shut down.")
            future = self._executor.submit(
                _mp_validate_worker,
                int(n),
                int(k),
                constraints_prim,
                str(request.request_id),
                str(request.agent_id),
                vec_prim,
                ts,
            )

        payload = future.result()
        return _payload_to_validation_result(payload, n=n)

    def sweep_shard_on_node(
        self,
        node_id: str,
        n: int,
        k: int,
        shard: ShardRange,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ShardSweepResult:
        if self._closed or self._executor is None:
            raise RuntimeError("MultiprocessClusterTransport has been shut down.")
        if self._statuses.get(node_id, NodeStatus.ONLINE) == NodeStatus.OFFLINE:
            raise ConnectionError(f"Node '{node_id}' is offline.")

        constraints_prim: List[Dict[str, Any]] = [
            dict(c) for c in (dynamic_constraints or [])
        ]
        with self._submit_lock:
            if self._closed or self._executor is None:
                raise RuntimeError("MultiprocessClusterTransport has been shut down.")
            future = self._executor.submit(
                _mp_sweep_worker,
                str(node_id),
                int(n),
                int(k),
                int(shard.shard_id),
                int(shard.start_rank),
                int(shard.end_rank),
                constraints_prim,
            )

        raw = future.result()
        return ShardSweepResult(**raw)

    def shutdown(self, wait: bool = True) -> None:
        with self._submit_lock:
            if self._closed:
                return
            self._closed = True
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=not wait)


def _recv_exact(sock: socket.socket, num_bytes: int) -> bytes:
    chunks: List[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise EOFError("Socket closed before reading full frame.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _encode_authenticated_frame(
    body_bytes: bytes,
    shared_secret: bytes,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
) -> bytes:
    total_len = HMAC_TAG_BYTES + len(body_bytes)
    if total_len > max_frame_bytes:
        raise ValueError(f"Frame size {total_len} exceeds max_frame_bytes={max_frame_bytes}.")
    tag = hmac.new(shared_secret, body_bytes, hashlib.sha256).digest()
    return struct.pack("!I", total_len) + tag + body_bytes


def _read_authenticated_frame(
    sock: socket.socket,
    shared_secret: bytes,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
) -> Tuple[bool, bytes]:
    """
    Read length-prefixed frame and verify HMAC-SHA256 BEFORE returning body bytes.
    Returns (hmac_ok, body_bytes). Raises ValueError/EOFError on framing violation.
    """
    header = _recv_exact(sock, 4)
    (frame_len,) = struct.unpack("!I", header)
    if frame_len < HMAC_TAG_BYTES or frame_len > max_frame_bytes:
        raise ValueError(
            f"Invalid frame length {frame_len} (allowed [{HMAC_TAG_BYTES}, {max_frame_bytes}])."
        )
    frame = _recv_exact(sock, frame_len)
    tag = frame[:HMAC_TAG_BYTES]
    body = frame[HMAC_TAG_BYTES:]
    expected_tag = hmac.new(shared_secret, body, hashlib.sha256).digest()
    return hmac.compare_digest(tag, expected_tag), body


class _AuthenticatedTcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_class: type,
        owner: "TcpNodeServer",
    ) -> None:
        self.owner = owner
        super().__init__(server_address, handler_class)


class _TcpNodeRequestHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server: _AuthenticatedTcpServer = self.server  # type: ignore[assignment]
        owner = server.owner
        self.request.settimeout(owner.socket_timeout)
        try:
            hmac_ok, body_bytes = _read_authenticated_frame(
                self.request,
                shared_secret=owner.shared_secret,
                max_frame_bytes=owner.max_frame_bytes,
            )
        except (EOFError, OSError, ValueError):
            with owner._metrics_lock:
                owner.rejected_frames += 1
            return

        if not hmac_ok:
            # Reject BEFORE any json.loads / dispatch
            with owner._metrics_lock:
                owner.rejected_frames += 1
            err_body = json.dumps(
                {"ok": False, "error": "hmac_verification_failed", "code": 401}
            ).encode("utf-8")
            try:
                self.request.sendall(
                    _encode_authenticated_frame(
                        err_body,
                        owner.shared_secret,
                        owner.max_frame_bytes,
                    )
                )
            except OSError:
                pass
            return

        # Only parse JSON after constant-time HMAC check succeeded
        try:
            msg = json.loads(body_bytes.decode("utf-8"))
            if not isinstance(msg, dict):
                raise ValueError("Request payload must be a JSON object.")
        except Exception as exc:
            with owner._metrics_lock:
                owner.rejected_frames += 1
            resp = {"ok": False, "error": f"invalid_json: {exc}", "code": 400}
            self._send_response(owner, resp)
            return

        with owner._metrics_lock:
            owner.dispatched_requests += 1

        try:
            resp = owner._dispatch(msg)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            resp = {"ok": False, "error": f"invalid_request: {exc}", "code": 400}
        self._send_response(owner, resp)

    def _send_response(self, owner: "TcpNodeServer", resp: Dict[str, Any]) -> None:
        body = json.dumps(resp, separators=(",", ":")).encode("utf-8")
        try:
            frame = _encode_authenticated_frame(
                body,
                owner.shared_secret,
                owner.max_frame_bytes,
            )
            self.request.sendall(frame)
        except (OSError, ValueError):
            pass


class TcpNodeServer:
    """
    Loopback TCP JSON-RPC node server with length-prefixed framing and pre-dispatch HMAC.
    """

    def __init__(
        self,
        node_id: str,
        host: str = "127.0.0.1",
        port: int = 0,
        shared_secret: Optional[bytes] = None,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
        socket_timeout: float = 5.0,
        auto_start: bool = True,
    ) -> None:
        if not isinstance(node_id, str) or not node_id:
            raise ValueError("node_id must be a non-empty string.")
        if max_frame_bytes < HMAC_TAG_BYTES + 2:
            raise ValueError("max_frame_bytes too small.")

        self.node_id = node_id
        self.host = host
        self.requested_port = port
        self.shared_secret = shared_secret if shared_secret is not None else os.urandom(32)
        self.max_frame_bytes = max_frame_bytes
        self.socket_timeout = socket_timeout

        self._metrics_lock = threading.Lock()
        self.rejected_frames = 0
        self.dispatched_requests = 0
        self._online = True

        self._server: Optional[_AuthenticatedTcpServer] = None
        self._thread: Optional[threading.Thread] = None

        if auto_start:
            self.start()

    @property
    def port(self) -> int:
        if self._server is None:
            return self.requested_port
        return int(self._server.server_address[1])

    @property
    def address(self) -> Tuple[str, int]:
        if self._server is None:
            return (self.host, self.requested_port)
        addr_host, addr_port = self._server.server_address
        return (str(addr_host), int(addr_port))

    def to_node_info(self, shard_id: int = 0) -> ClusterNodeInfo:
        return ClusterNodeInfo(
            node_id=self.node_id,
            host=self.address[0],
            port=self.address[1],
            status=NodeStatus.ONLINE if self._online else NodeStatus.OFFLINE,
            shard_id=shard_id,
        )

    def start(self) -> None:
        if self._server is not None:
            return
        self._server = _AuthenticatedTcpServer(
            (self.host, self.requested_port),
            _TcpNodeRequestHandler,
            owner=self,
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name=f"TcpNodeServer-{self.node_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)

    def __enter__(self) -> "TcpNodeServer":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()

    def _dispatch(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        op = msg.get("op")
        if op == "health_check":
            return {"ok": True, "node_id": self.node_id, "healthy": self._online}

        if op == "validate":
            raw_n = msg["n"]
            raw_k = msg["k"]
            if not _is_strict_int(raw_n) or not _is_strict_int(raw_k):
                raise TypeError("n and k must be integers.")
            n = int(raw_n)
            k = int(raw_k)
            dyn = msg.get("dynamic_constraints")
            if dyn is None:
                dyn = []
            if not isinstance(dyn, list) or not all(isinstance(d, dict) for d in dyn):
                raise TypeError("'dynamic_constraints' must be a list of JSON objects.")
            req_dict = msg["request"]
            if not isinstance(req_dict, dict):
                raise TypeError("'request' must be a JSON object.")
            raw_ts = req_dict["timestamp"]
            if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
                raise TypeError("'timestamp' must be numeric, not bool.")
            validator = _build_local_validator(n=n, k=k, dynamic_constraints=dyn)
            req = ValidationRequest(
                agent_id=str(req_dict["agent_id"]),
                decision_vector=req_dict["decision_vector"],
                timestamp=float(raw_ts),
                request_id=str(req_dict["request_id"]),
            )
            res = validator.validate(req)
            return {"ok": True, "result": _validation_result_to_payload(res)}

        if op == "sweep_shard":
            raw_n = msg["n"]
            raw_k = msg["k"]
            raw_sid = msg["shard_id"]
            raw_start = msg["start_rank"]
            raw_end = msg["end_rank"]
            if not all(
                _is_strict_int(v)
                for v in (raw_n, raw_k, raw_sid, raw_start, raw_end)
            ):
                raise TypeError("sweep_shard numeric fields must be integers.")
            n = int(raw_n)
            k = int(raw_k)
            shard_id = int(raw_sid)
            start_rank = int(raw_start)
            end_rank = int(raw_end)
            if shard_id < 0 or start_rank < 0 or end_rank < start_rank:
                raise ValueError("Invalid shard range parameters.")
            dyn = msg.get("dynamic_constraints")
            if dyn is None:
                dyn = []
            if not isinstance(dyn, list) or not all(isinstance(d, dict) for d in dyn):
                raise TypeError("'dynamic_constraints' must be a list of JSON objects.")
            raw = _execute_shard_sweep_local(
                node_id=self.node_id,
                n=n,
                k=k,
                shard_id=shard_id,
                start_rank=start_rank,
                end_rank=end_rank,
                dynamic_constraints=dyn,
            )
            return {"ok": True, "sweep": raw}

        return {"ok": False, "error": f"unknown_op: {op!r}", "code": 400}


class TcpClusterTransport(DistributedNodeTransport):
    """
    Client RPC transport communicating with `TcpNodeServer` instances over TCP
    using length-prefixed frames authenticated via HMAC-SHA256.
    """

    def __init__(
        self,
        nodes: Sequence[ClusterNodeInfo],
        shared_secret: bytes,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
        socket_timeout: float = 5.0,
    ) -> None:
        if not nodes:
            raise ValueError("nodes must be non-empty.")
        if not isinstance(shared_secret, (bytes, bytearray)) or not shared_secret:
            raise ValueError("shared_secret must be non-empty bytes.")
        self._nodes: Dict[str, ClusterNodeInfo] = {n.node_id: n for n in nodes}
        self._shared_secret = bytes(shared_secret)
        self._max_frame_bytes = max_frame_bytes
        self._socket_timeout = socket_timeout

    def _rpc(self, node_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        info = self._nodes.get(node_id)
        if info is None or info.port is None:
            raise ConnectionError(f"Unknown or unaddressed TCP node '{node_id}'.")
        if info.status == NodeStatus.OFFLINE:
            raise ConnectionError(f"Node '{node_id}' is marked offline.")

        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        frame = _encode_authenticated_frame(
            body,
            shared_secret=self._shared_secret,
            max_frame_bytes=self._max_frame_bytes,
        )

        with socket.create_connection(
            (info.host, info.port), timeout=self._socket_timeout
        ) as sock:
            sock.settimeout(self._socket_timeout)
            sock.sendall(frame)
            hmac_ok, resp_bytes = _read_authenticated_frame(
                sock,
                shared_secret=self._shared_secret,
                max_frame_bytes=self._max_frame_bytes,
            )

        if not hmac_ok:
            raise PermissionError("Response HMAC verification failed.")
        resp = json.loads(resp_bytes.decode("utf-8"))
        if not resp.get("ok"):
            if resp.get("code") == 401 or resp.get("error") == "hmac_verification_failed":
                raise PermissionError(f"Server rejected frame: {resp.get('error')}")
            raise RuntimeError(f"TCP RPC error on node '{node_id}': {resp.get('error')}")
        return resp

    def health_check(self, node_id: str) -> bool:
        try:
            resp = self._rpc(node_id, {"op": "health_check"})
            return bool(resp.get("healthy", False))
        except Exception:
            return False

    def validate_on_node(
        self,
        node_id: str,
        request: ValidationRequest,
        n: int,
        k: int,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ValidationResult:
        ts = float(request.timestamp) if request.timestamp else time.time()
        resp = self._rpc(
            node_id,
            {
                "op": "validate",
                "n": int(n),
                "k": int(k),
                "dynamic_constraints": dynamic_constraints or [],
                "request": {
                    "request_id": request.request_id,
                    "agent_id": request.agent_id,
                    "decision_vector": list(request.decision_vector),
                    "timestamp": ts,
                },
            },
        )
        return _payload_to_validation_result(resp["result"], n=n)

    def sweep_shard_on_node(
        self,
        node_id: str,
        n: int,
        k: int,
        shard: ShardRange,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> ShardSweepResult:
        resp = self._rpc(
            node_id,
            {
                "op": "sweep_shard",
                "n": int(n),
                "k": int(k),
                "shard_id": int(shard.shard_id),
                "start_rank": int(shard.start_rank),
                "end_rank": int(shard.end_rank),
                "dynamic_constraints": dynamic_constraints or [],
            },
        )
        return ShardSweepResult(**resp["sweep"])


class DistributedClCluster:
    """
    Coordinator for distributed Cl(n,k) validation, quorum consensus,
    and parallel rank-sharded sweeps across cluster nodes.
    """

    def __init__(
        self,
        nodes: Sequence[ClusterNodeInfo],
        transport: Optional[DistributedNodeTransport] = None,
        n: int = 32,
        k: int = 8,
        replication_factor: int = 3,
        quorum: int = 2,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        if not _is_strict_int(n) or not _is_strict_int(k) or not (1 <= k <= n):
            raise ValueError(f"Invalid Cl(n,k) parameters: n={n!r}, k={k!r}.")
        if not nodes:
            raise ValueError("Cluster requires at least one ClusterNodeInfo.")

        node_ids = [node.node_id for node in nodes]
        if len(set(node_ids)) != len(node_ids):
            raise ValueError("Duplicate node_id detected in cluster nodes.")

        if not _is_strict_int(replication_factor) or not _is_strict_int(quorum):
            raise ValueError("quorum and replication_factor must be integers.")
        if not (1 <= quorum <= replication_factor <= len(nodes)):
            raise ValueError(
                f"Invalid quorum/replication parameters: must satisfy "
                f"1 <= quorum ({quorum}) <= replication_factor ({replication_factor}) "
                f"<= len(nodes) ({len(nodes)})."
            )

        self.nodes: List[ClusterNodeInfo] = list(nodes)
        self._node_ids: List[str] = node_ids
        self.n = n
        self.k = k
        self.replication_factor = replication_factor
        self.quorum = quorum
        self.dynamic_constraints: List[Dict[str, Any]] = [
            dict(c) for c in (dynamic_constraints or [])
        ]
        self.transport: DistributedNodeTransport = (
            transport if transport is not None else InProcessClusterTransport(nodes=self.nodes)
        )

    def __enter__(self) -> "DistributedClCluster":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        self.transport.shutdown()

    def _normalize_request(self, request: ValidationRequest) -> ValidationRequest:
        """
        Normalize falsy request.timestamp once at the coordinator so honest
        replicas compute identical ISO timestamps and cert_hash values.
        """
        if request.timestamp:
            return request
        norm_ts = time.time()
        return ValidationRequest(
            agent_id=request.agent_id,
            decision_vector=request.decision_vector,
            context=dict(request.context),
            timestamp=norm_ts,
            request_id=request.request_id,
        )

    def validate_distributed(
        self,
        request: ValidationRequest,
        quorum: Optional[int] = None,
    ) -> DistributedValidationResult:
        """
        Route `request` via deterministic HRW hashing to `replication_factor`
        nodes and enforce quorum consensus on `(is_valid, config_indices, cert_hash)`.
        Fails over across replicas if primary is offline; fails closed if quorum is lost.
        """
        t0 = time.perf_counter()
        effective_quorum = self.quorum if quorum is None else quorum
        if not _is_strict_int(effective_quorum) or not (
            1 <= effective_quorum <= self.replication_factor
        ):
            raise ValueError(
                f"quorum={effective_quorum!r} must satisfy "
                f"1 <= quorum <= replication_factor ({self.replication_factor})."
            )

        norm_req = self._normalize_request(request)
        ts_iso = datetime.fromtimestamp(norm_req.timestamp, tz=timezone.utc).isoformat()
        routed_nodes = ClSpacePartitioner.route_key(
            norm_req.request_id,
            self._node_ids,
            replication_factor=self.replication_factor,
        )

        node_responses: Dict[str, ValidationResult] = {}
        failed_nodes: List[str] = []

        # Query all routed replicas concurrently (with order-preserving aggregation)
        with ThreadPoolExecutor(max_workers=len(routed_nodes)) as pool:
            future_map = {
                pool.submit(
                    self.transport.validate_on_node,
                    nid,
                    norm_req,
                    self.n,
                    self.k,
                    self.dynamic_constraints,
                ): nid
                for nid in routed_nodes
            }
            for future in as_completed(future_map):
                nid = future_map[future]
                try:
                    node_responses[nid] = future.result()
                except Exception:
                    failed_nodes.append(nid)

        failed_set = set(failed_nodes)
        failed_nodes_ordered = [nid for nid in routed_nodes if nid in failed_set]
        participating = [nid for nid in routed_nodes if nid in node_responses]

        # Consensus key: (is_valid, config_indices, cert_hash)
        votes: Counter[Tuple[bool, Optional[Tuple[int, ...]], str]] = Counter()
        key_by_node: Dict[str, Tuple[bool, Optional[Tuple[int, ...]], str]] = {}
        for nid in participating:
            res = node_responses[nid]
            cfg_indices = res.config.indices if res.config is not None else None
            vote_key = (bool(res.is_valid), cfg_indices, str(res.cert_hash))
            key_by_node[nid] = vote_key
            votes[vote_key] += 1

        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not votes:
            return DistributedValidationResult(
                request_id=norm_req.request_id,
                is_valid=False,
                config=None,
                cert_hash="",
                quorum_reached=False,
                quorum_required=effective_quorum,
                agreeing_nodes=[],
                participating_nodes=participating,
                failed_nodes=failed_nodes_ordered,
                divergent_nodes=[],
                failed=["distributed_quorum_failed"],
                validation_time_ms=elapsed_ms,
                timestamp=ts_iso,
                consensus_result=None,
            )

        winning_key, winning_count = votes.most_common(1)[0]
        if winning_count < effective_quorum:
            return DistributedValidationResult(
                request_id=norm_req.request_id,
                is_valid=False,
                config=None,
                cert_hash="",
                quorum_reached=False,
                quorum_required=effective_quorum,
                agreeing_nodes=[],
                participating_nodes=participating,
                failed_nodes=failed_nodes_ordered,
                divergent_nodes=list(participating),
                failed=["distributed_quorum_failed"],
                validation_time_ms=elapsed_ms,
                timestamp=ts_iso,
                consensus_result=None,
            )

        agreeing = [nid for nid in participating if key_by_node[nid] == winning_key]
        divergent = [nid for nid in participating if key_by_node[nid] != winning_key]
        rep_result = node_responses[agreeing[0]]

        return DistributedValidationResult(
            request_id=norm_req.request_id,
            is_valid=bool(rep_result.is_valid),
            config=rep_result.config,
            cert_hash=rep_result.cert_hash,
            quorum_reached=True,
            quorum_required=effective_quorum,
            agreeing_nodes=agreeing,
            participating_nodes=participating,
            failed_nodes=failed_nodes_ordered,
            divergent_nodes=divergent,
            failed=list(rep_result.constraints.failed),
            validation_time_ms=elapsed_ms,
            timestamp=rep_result.timestamp,
            consensus_result=rep_result,
        )

    def validate_batch_distributed(
        self,
        requests: Sequence[ValidationRequest],
        quorum: Optional[int] = None,
    ) -> List[DistributedValidationResult]:
        """Validate a sequence of requests preserving strict input ordering."""
        if not requests:
            return []

        results: List[Optional[DistributedValidationResult]] = [None] * len(requests)
        workers = min(len(requests), max(1, len(self.nodes)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(self.validate_distributed, req, quorum): idx
                for idx, req in enumerate(requests)
            }
            for future in as_completed(future_map):
                idx = future_map[future]
                results[idx] = future.result()

        return [r for r in results if r is not None]

    def distributed_space_sweep(
        self,
        n: Optional[int] = None,
        k: Optional[int] = None,
        num_shards: Optional[int] = None,
        max_rank_limit: Optional[int] = None,
        dynamic_constraints: Optional[List[Dict[str, Any]]] = None,
    ) -> DistributedSweepReport:
        """
        Partition [0, C(n,k)) (or bounded prefix) into disjoint ShardRanges,
        dispatch across healthy cluster nodes in parallel, and compute a Merkle root.
        """
        t0 = time.perf_counter()
        eff_n = self.n if n is None else n
        eff_k = self.k if k is None else k
        eff_shards = len(self.nodes) if num_shards is None else num_shards
        eff_dyn = (
            self.dynamic_constraints
            if dynamic_constraints is None
            else [dict(c) for c in dynamic_constraints]
        )

        shards = ClSpacePartitioner.partition_ranks(
            n=eff_n,
            k=eff_k,
            num_shards=eff_shards,
            max_rank_limit=max_rank_limit,
        )
        total_space_size = math.comb(eff_n, eff_k)
        expected_checked = sum(s.size for s in shards)

        healthy_nodes = [nid for nid in self._node_ids if self.transport.health_check(nid)]
        assign_pool = healthy_nodes if healthy_nodes else list(self._node_ids)

        shard_results: List[Optional[ShardSweepResult]] = [None] * len(shards)
        workers = max(1, min(len(shards), len(assign_pool)))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {}
            for idx, shard in enumerate(shards):
                target_node = assign_pool[idx % len(assign_pool)]
                fut = pool.submit(
                    self.transport.sweep_shard_on_node,
                    target_node,
                    eff_n,
                    eff_k,
                    shard,
                    eff_dyn,
                )
                future_map[fut] = (idx, shard, target_node)

            for fut in as_completed(future_map):
                idx, shard, target_node = future_map[fut]
                try:
                    shard_results[idx] = fut.result()
                except Exception as exc:
                    shard_results[idx] = ShardSweepResult(
                        shard_id=shard.shard_id,
                        node_id=target_node,
                        start_rank=shard.start_rank,
                        end_rank=shard.end_rank,
                        checked_count=0,
                        valid_count=0,
                        invalid_count=0,
                        receipt_hash="",
                        elapsed_ms=0.0,
                        succeeded=False,
                        error=str(exc),
                    )

        ordered_results = [r for r in shard_results if r is not None]
        all_ok = all(r.succeeded for r in ordered_results) and (
            sum(r.checked_count for r in ordered_results) == expected_checked
        )
        merkle = (
            _compute_merkle_root([r.receipt_hash for r in ordered_results])
            if all(r.succeeded for r in ordered_results)
            else ""
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return DistributedSweepReport(
            n=eff_n,
            k=eff_k,
            total_space_size=total_space_size,
            expected_checked_count=expected_checked,
            total_checked_count=sum(r.checked_count for r in ordered_results),
            total_valid_count=sum(r.valid_count for r in ordered_results),
            total_invalid_count=sum(r.invalid_count for r in ordered_results),
            shards=ordered_results,
            merkle_root=merkle,
            elapsed_ms=elapsed_ms,
            all_shards_succeeded=all_ok,
        )
