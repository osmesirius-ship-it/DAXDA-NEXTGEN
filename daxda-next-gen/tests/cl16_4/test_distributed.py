# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Tests for Distributed Cl(n,k) Governance Across Nodes (Milestone M4)
====================================================================
"""

import hashlib
import hmac
import json
import math
import socket
import struct
import pytest

from daxda_engine.cl16_4.validation.distributed import (
    ClSpacePartitioner,
    ClusterNodeInfo,
    DistributedClCluster,
    InProcessClusterTransport,
    MultiprocessClusterTransport,
    NodeStatus,
    ShardRange,
    TcpClusterTransport,
    TcpNodeServer,
    _encode_authenticated_frame,
    _read_authenticated_frame,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest


def _make_nodes(count: int = 3) -> list[ClusterNodeInfo]:
    return [
        ClusterNodeInfo(node_id=f"node-{i}", shard_id=i)
        for i in range(count)
    ]


class TestPartitioningAndRouting:
    @pytest.mark.parametrize(
        "n,k,shards",
        [
            (16, 4, 1),
            (16, 4, 4),
            (16, 4, 7),
            (32, 8, 3),
            (32, 8, 16),
            (32, 8, 128),
            (4, 2, 10),  # num_shards > C(4,2)=6
        ],
    )
    def test_exact_disjoint_partitioning(self, n: int, k: int, shards: int):
        total = math.comb(n, k)
        ranges = ClSpacePartitioner.partition_ranks(n=n, k=k, num_shards=shards)
        assert len(ranges) == shards
        assert ranges[0].start_rank == 0
        assert ranges[-1].end_rank == total

        covered = 0
        for idx, sr in enumerate(ranges):
            assert sr.shard_id == idx
            assert sr.start_rank <= sr.end_rank
            if idx > 0:
                assert sr.start_rank == ranges[idx - 1].end_rank
            covered += sr.size
        assert covered == total

    def test_cl32_8_partition_total_10_518_300(self):
        ranges = ClSpacePartitioner.partition_ranks(n=32, k=8, num_shards=11)
        assert sum(r.size for r in ranges) == 10_518_300
        assert ranges[0].start_rank == 0
        assert ranges[-1].end_rank == 10_518_300

    def test_deterministic_hrw_routing(self):
        nodes = [f"node-{i}" for i in range(7)]
        r1 = ClSpacePartitioner.route_key("req-alpha-42", nodes, replication_factor=3)
        r2 = ClSpacePartitioner.route_key("req-alpha-42", nodes, replication_factor=3)
        assert r1 == r2
        assert len(r1) == 3
        assert len(set(r1)) == 3

        # Different keys spread across nodes
        primaries = {
            ClSpacePartitioner.route_key(f"req-{i}", nodes, replication_factor=1)[0]
            for i in range(50)
        }
        assert len(primaries) > 1

    def test_partitioner_invalid_inputs(self):
        with pytest.raises(ValueError):
            ClSpacePartitioner.partition_ranks(n=8, k=9, num_shards=2)
        with pytest.raises(ValueError):
            ClSpacePartitioner.partition_ranks(n=16, k=4, num_shards=0)
        with pytest.raises(ValueError):
            ClSpacePartitioner.route_key("k", [], replication_factor=1)
        with pytest.raises(ValueError):
            ClSpacePartitioner.route_key("k", ["a", "a"], replication_factor=1)
        with pytest.raises(ValueError):
            ClSpacePartitioner.route_key("k", ["a", "b"], replication_factor=3)


class TestClusterValidationAndFaultTolerance:
    def test_quorum_parameter_validation(self):
        nodes = _make_nodes(3)
        with pytest.raises(ValueError):
            DistributedClCluster(nodes=nodes, replication_factor=3, quorum=4)
        with pytest.raises(ValueError):
            DistributedClCluster(nodes=nodes, replication_factor=4, quorum=2)
        with pytest.raises(ValueError):
            DistributedClCluster(nodes=nodes, replication_factor=2, quorum=0)
        with pytest.raises(ValueError):
            DistributedClCluster(nodes=[], replication_factor=1, quorum=1)
        with pytest.raises(ValueError):
            DistributedClCluster(
                nodes=[ClusterNodeInfo("dup"), ClusterNodeInfo("dup")],
                replication_factor=1,
                quorum=1,
            )

    def test_inprocess_quorum_agreement_and_failover(self):
        nodes = _make_nodes(4)
        transport = InProcessClusterTransport(nodes=nodes)
        cluster = DistributedClCluster(
            nodes=nodes,
            transport=transport,
            n=32,
            k=8,
            replication_factor=3,
            quorum=2,
            dynamic_constraints=[{"name": "no_dim_31", "excludes": [31]}],
        )

        vec = [float(i) for i in range(31)] + [-5.0]
        req = ValidationRequest(
            agent_id="agent_dist",
            decision_vector=vec,
            timestamp=1700000100.0,
            request_id="dist-req-1",
        )

        res = cluster.validate_distributed(req)
        assert res.quorum_reached is True
        assert res.is_valid is True
        assert res.config is not None
        assert res.config.indices == (23, 24, 25, 26, 27, 28, 29, 30)
        assert len(res.agreeing_nodes) == 3
        assert res.divergent_nodes == []
        assert res.failed_nodes == []

        # Take primary offline -> replica failover still achieves quorum=2
        routed = ClSpacePartitioner.route_key(
            req.request_id, [n.node_id for n in nodes], replication_factor=3
        )
        primary_id = routed[0]
        transport.set_node_offline(primary_id)

        res_failover = cluster.validate_distributed(req)
        assert res_failover.quorum_reached is True
        assert res_failover.is_valid is True
        assert res_failover.cert_hash == res.cert_hash
        assert res_failover.failed_nodes == [primary_id]
        assert len(res_failover.agreeing_nodes) == 2

    def test_byzantine_fault_outvoted_and_quorum_loss_fails_closed(self):
        nodes = _make_nodes(3)
        transport = InProcessClusterTransport(nodes=nodes)
        cluster = DistributedClCluster(
            nodes=nodes,
            transport=transport,
            n=32,
            k=8,
            replication_factor=3,
            quorum=2,
            dynamic_constraints=[{"name": "no_dim_31", "excludes": [31]}],
        )

        # Decision hits excluded dim 31 -> ground truth is invalid
        bad_vec = [float(i) for i in range(32)]
        req = ValidationRequest(
            agent_id="agent_byz",
            decision_vector=bad_vec,
            timestamp=1700000200.0,
            request_id="byz-req-1",
        )

        # Node 0 lies and claims valid with forged indices and cert_hash
        transport.inject_byzantine_response(
            "node-0",
            forced_is_valid=True,
            forced_indices=(0, 1, 2, 3, 4, 5, 6, 7),
            forced_cert_hash="deadbeef00000000",
        )
        res = cluster.validate_distributed(req)
        assert res.quorum_reached is True
        assert res.is_valid is False
        assert "no_dim_31" in res.failed
        assert res.divergent_nodes == ["node-0"]
        assert sorted(res.agreeing_nodes) == ["node-1", "node-2"]

        # Now node-1 goes offline -> only node-2 (invalid) and node-0 (Byzantine valid) respond
        # Neither reaches quorum=2 -> must fail closed
        transport.set_node_offline("node-1")
        res_lost = cluster.validate_distributed(req)
        assert res_lost.quorum_reached is False
        assert res_lost.is_valid is False
        assert res_lost.failed == ["distributed_quorum_failed"]
        assert res_lost.agreeing_nodes == []

        # Also test 2 nodes offline -> quorum lost -> fail closed
        transport.clear_byzantine_response("node-0")
        transport.set_node_offline("node-0")
        res_offline = cluster.validate_distributed(req)
        assert res_offline.quorum_reached is False
        assert res_offline.is_valid is False
        assert res_offline.failed == ["distributed_quorum_failed"]

    def test_falsy_timestamp_quorum_agreement(self):
        nodes = _make_nodes(3)
        cluster = DistributedClCluster(
            nodes=nodes,
            n=32,
            k=8,
            replication_factor=3,
            quorum=3,
        )
        vec = [float(i) for i in range(32)]
        req_zero_ts = ValidationRequest(
            agent_id="agent_ts",
            decision_vector=vec,
            timestamp=0.0,
            request_id="zero-ts-req",
        )
        res = cluster.validate_distributed(req_zero_ts)
        assert res.quorum_reached is True
        assert res.is_valid is True
        assert len(res.agreeing_nodes) == 3
        assert res.divergent_nodes == []
        assert res.cert_hash != ""

    def test_batch_ordering_preservation(self):
        nodes = _make_nodes(4)
        cluster = DistributedClCluster(
            nodes=nodes,
            n=32,
            k=8,
            replication_factor=3,
            quorum=2,
        )
        requests = []
        for idx in range(20):
            vec = [0.0] * 32
            for j in range(8):
                vec[(idx + j) % 32] = float(10 - j)
            requests.append(
                ValidationRequest(
                    agent_id=f"batch_agent_{idx}",
                    decision_vector=vec,
                    timestamp=1700000500.0 + idx,
                    request_id=f"batch-req-{idx:03d}",
                )
            )

        results = cluster.validate_batch_distributed(requests)
        assert len(results) == 20
        for idx, res in enumerate(results):
            assert res.request_id == f"batch-req-{idx:03d}"
            assert res.quorum_reached is True
            assert res.is_valid is True
            expected_indices = tuple(sorted((idx + j) % 32 for j in range(8)))
            assert res.config is not None
            assert res.config.indices == expected_indices


class TestMultiprocessSpawnTransport:
    def test_multiprocess_spawn_sweep_and_validation(self):
        nodes = _make_nodes(3)
        inproc_cluster = DistributedClCluster(
            nodes=nodes,
            n=16,
            k=4,
            replication_factor=3,
            quorum=2,
            dynamic_constraints=[{"name": "exclude_0", "excludes": [0]}],
        )
        inproc_sweep = inproc_cluster.distributed_space_sweep(n=16, k=4, num_shards=4)
        assert inproc_sweep.all_shards_succeeded is True
        assert inproc_sweep.total_checked_count == 1820
        assert inproc_sweep.total_valid_count == math.comb(15, 4)  # 1365
        assert inproc_sweep.total_invalid_count == 1820 - math.comb(15, 4)  # 455

        with MultiprocessClusterTransport(nodes=nodes, max_workers=2) as mp_transport:
            with DistributedClCluster(
                nodes=nodes,
                transport=mp_transport,
                n=16,
                k=4,
                replication_factor=3,
                quorum=2,
                dynamic_constraints=[{"name": "exclude_0", "excludes": [0]}],
            ) as mp_cluster:
                # Full Cl(16,4) sweep across spawned processes
                mp_sweep = mp_cluster.distributed_space_sweep(n=16, k=4, num_shards=4)
                assert mp_sweep.all_shards_succeeded is True
                assert mp_sweep.total_checked_count == 1820
                assert mp_sweep.total_valid_count == inproc_sweep.total_valid_count
                assert mp_sweep.total_invalid_count == inproc_sweep.total_invalid_count
                assert mp_sweep.merkle_root == inproc_sweep.merkle_root

                # Bounded Cl(32,8) sweep across spawned processes
                cl32_sweep = mp_cluster.distributed_space_sweep(
                    n=32,
                    k=8,
                    num_shards=4,
                    max_rank_limit=600,
                )
                assert cl32_sweep.all_shards_succeeded is True
                assert cl32_sweep.total_space_size == 10_518_300
                assert cl32_sweep.expected_checked_count == 600
                assert cl32_sweep.total_checked_count == 600
                assert len(cl32_sweep.merkle_root) == 64

                # Validation across spawned processes on Cl(32,8)
                cl32_cluster = DistributedClCluster(
                    nodes=nodes,
                    transport=mp_transport,
                    n=32,
                    k=8,
                    replication_factor=3,
                    quorum=2,
                )
                vec = [float(i) for i in range(32)]
                res = cl32_cluster.validate_distributed(
                    ValidationRequest(
                        agent_id="mp_agent",
                        decision_vector=vec,
                        timestamp=0.0,
                        request_id="mp-cl32-1",
                    )
                )
                assert res.quorum_reached is True
                assert res.is_valid is True
                assert res.config is not None
                assert res.config.indices == (24, 25, 26, 27, 28, 29, 30, 31)

            # After shutdown via context manager, transport refuses further work
            assert mp_transport.health_check("node-0") is False
            with pytest.raises(RuntimeError):
                mp_transport.validate_on_node(
                    "node-0",
                    ValidationRequest(agent_id="x", decision_vector=[0.1] * 16),
                    n=16,
                    k=4,
                )


class TestTcpLoopbackCluster:
    def test_tcp_loopback_validation_sweep_and_failover(self):
        secret = b"daxda-cluster-test-secret-key-01"
        servers = [
            TcpNodeServer(node_id=f"tcp-node-{i}", shared_secret=secret)
            for i in range(3)
        ]
        try:
            node_infos = [srv.to_node_info(shard_id=i) for i, srv in enumerate(servers)]
            transport = TcpClusterTransport(nodes=node_infos, shared_secret=secret)

            for info in node_infos:
                assert transport.health_check(info.node_id) is True

            cluster = DistributedClCluster(
                nodes=node_infos,
                transport=transport,
                n=32,
                k=8,
                replication_factor=3,
                quorum=2,
                dynamic_constraints=[{"name": "no_dim_0", "excludes": [0]}],
            )

            vec = [-1.0] + [float(i) for i in range(1, 32)]
            req = ValidationRequest(
                agent_id="tcp_agent",
                decision_vector=vec,
                timestamp=0.0,
                request_id="tcp-req-1",
            )
            res = cluster.validate_distributed(req)
            assert res.quorum_reached is True
            assert res.is_valid is True
            assert len(res.agreeing_nodes) == 3

            # Bounded Cl(32,8) sweep over TCP matches in-process Merkle root
            tcp_sweep = cluster.distributed_space_sweep(
                n=32, k=8, num_shards=3, max_rank_limit=300
            )
            inproc_cluster = DistributedClCluster(
                nodes=node_infos,
                n=32,
                k=8,
                replication_factor=3,
                quorum=2,
                dynamic_constraints=[{"name": "no_dim_0", "excludes": [0]}],
            )
            inproc_sweep = inproc_cluster.distributed_space_sweep(
                n=32, k=8, num_shards=3, max_rank_limit=300
            )
            assert tcp_sweep.all_shards_succeeded is True
            assert tcp_sweep.total_checked_count == 300
            assert tcp_sweep.merkle_root == inproc_sweep.merkle_root

            # Stopping 1 server triggers replica failover and still meets quorum=2
            servers[0].stop()
            assert transport.health_check("tcp-node-0") is False
            res_failover = cluster.validate_distributed(req)
            assert res_failover.quorum_reached is True
            assert res_failover.is_valid is True
            assert res_failover.failed_nodes == ["tcp-node-0"]

            # Stopping a second server loses quorum -> fail closed
            servers[1].stop()
            res_lost = cluster.validate_distributed(req)
            assert res_lost.quorum_reached is False
            assert res_lost.is_valid is False
            assert res_lost.failed == ["distributed_quorum_failed"]
        finally:
            for srv in servers:
                srv.stop()

    def test_tcp_hmac_rejects_tampered_frames_before_json_dispatch(self):
        secret = b"authentic-hmac-key"
        wrong_secret = b"attacker-wrong-key"
        with TcpNodeServer(node_id="tcp-sec", shared_secret=secret, max_frame_bytes=4096) as srv:
            node_info = srv.to_node_info()

            # 1. Wrong secret client fails HMAC check before dispatch
            bad_transport = TcpClusterTransport(nodes=[node_info], shared_secret=wrong_secret)
            with pytest.raises(PermissionError, match=r"(?i)hmac"):
                bad_transport.validate_on_node(
                    "tcp-sec",
                    ValidationRequest(agent_id="evil", decision_vector=[0.1] * 16),
                    n=16,
                    k=4,
                )
            assert srv.rejected_frames == 1
            assert srv.dispatched_requests == 0

            # 2. Tampered frame with invalid JSON body + bad HMAC is rejected BEFORE json.loads
            body = b"{not-even-valid-json!!!"
            bad_tag = hmac.new(secret, b"different-body", hashlib.sha256).digest()
            tampered_frame = struct.pack("!I", len(bad_tag) + len(body)) + bad_tag + body
            with socket.create_connection(srv.address, timeout=2.0) as sock:
                sock.sendall(tampered_frame)
                hdr = sock.recv(4)
                assert len(hdr) == 4
                (resp_len,) = struct.unpack("!I", hdr)
                resp_frame = sock.recv(resp_len)
                assert b"hmac_verification_failed" in resp_frame

            assert srv.rejected_frames == 2
            assert srv.dispatched_requests == 0

            # 3. Oversized frame length (> max_frame_bytes) rejected cleanly without dispatch
            with socket.create_connection(srv.address, timeout=2.0) as sock:
                sock.sendall(struct.pack("!I", 999_999))
                eof = sock.recv(64)
                assert eof == b""

            assert srv.rejected_frames == 3
            assert srv.dispatched_requests == 0

            # 4. Legitimate client with valid HMAC succeeds
            good_transport = TcpClusterTransport(nodes=[node_info], shared_secret=secret)
            assert good_transport.health_check("tcp-sec") is True
            assert srv.dispatched_requests == 1

    def test_tcp_malformed_authenticated_rpc_returns_400_without_crashing(self):
        secret = b"authentic-hmac-key"
        with TcpNodeServer(node_id="tcp-err", shared_secret=secret) as srv:
            node_info = srv.to_node_info()

            malformed_payloads = [
                {"op": "validate"},
                {"op": "validate", "n": True, "k": 4, "request": {}},
                {"op": "validate", "n": 16, "k": 4, "request": "not-a-dict"},
                {
                    "op": "validate",
                    "n": 16,
                    "k": 4,
                    "dynamic_constraints": ["bad"],
                    "request": {
                        "agent_id": "a",
                        "decision_vector": [0.1] * 16,
                        "timestamp": 1.0,
                        "request_id": "r",
                    },
                },
                {"op": "sweep", "n": "bad"},
                {"op": "sweep_shard", "n": "bad"},
                {"op": "sweep_shard", "n": 16, "k": 4, "shard_id": 0, "start_rank": 10, "end_rank": 5},
            ]

            for payload in malformed_payloads:
                frame = _encode_authenticated_frame(
                    json.dumps(payload).encode("utf-8"),
                    shared_secret=secret,
                )
                with socket.create_connection(srv.address, timeout=2.0) as sock:
                    sock.sendall(frame)
                    hmac_ok, resp_bytes = _read_authenticated_frame(
                        sock, shared_secret=secret
                    )
                assert hmac_ok is True
                resp = json.loads(resp_bytes.decode("utf-8"))
                assert resp["ok"] is False
                assert resp["code"] == 400
                assert "error" in resp

            # Server remains healthy and serves valid requests afterwards
            transport = TcpClusterTransport(nodes=[node_info], shared_secret=secret)
            assert transport.health_check("tcp-err") is True
            res = transport.validate_on_node(
                "tcp-err",
                ValidationRequest(
                    agent_id="post_err",
                    decision_vector=[float(i) for i in range(16)],
                    timestamp=1700000900.0,
                    request_id="post-err-1",
                ),
                n=16,
                k=4,
            )
            assert res.is_valid is True
            assert res.config is not None
            assert res.config.indices == (12, 13, 14, 15)
