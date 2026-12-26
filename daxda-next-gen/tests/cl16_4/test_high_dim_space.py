# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
Unit Tests for High-Dimensional Sparse Cl(n,k) Combinatorial Space
==================================================================
"""

import json
import math
import tracemalloc
import numpy as np
import pytest

from daxda_engine.cl16_4.combinatorics.cl_space import ClSpace
from daxda_engine.cl16_4.combinatorics.high_dim_space import (
    CL32_8,
    GeneralizedConstraintSystem,
    LARGE_SPACE_MATERIALIZATION_LIMIT,
    SparseClConfig,
    SparseClSpace,
    SparseHyperValidator,
)
from daxda_engine.cl16_4.validation.validator import ValidationRequest


class TestSparseClConfig:
    def test_valid_config_and_bitmask_hash(self):
        cfg = SparseClConfig(indices=(0, 3, 7, 15, 16, 20, 28, 31), n=32)
        expected_mask = sum(1 << i for i in cfg.indices)
        assert cfg.bitmask == expected_mask
        assert len(cfg.hash) == 16
        cfg2 = SparseClConfig(indices=(0, 3, 7, 15, 16, 20, 28, 31), n=32)
        assert cfg == cfg2
        assert hash(cfg) == hash(cfg2)
        assert cfg.hash == cfg2.hash

    @pytest.mark.parametrize(
        "indices,n",
        [
            ((), 32),
            ((3, 1, 5), 32),  # unsorted
            ((1, 1, 2), 32),  # duplicate
            ((-1, 2, 3), 32),  # negative
            ((0, 1, 32), 32),  # >= n
            ((True, 1, 2), 32),  # bool index
            ((0, 1), 0),  # invalid n
        ],
    )
    def test_invalid_config_raises_value_error(self, indices, n):
        with pytest.raises(ValueError):
            SparseClConfig(indices=indices, n=n)


class TestSparseClSpaceScalingAndBijection:
    def test_cl32_8_and_higher_dimensions(self):
        assert CL32_8.n == 32
        assert CL32_8.k == 8
        assert CL32_8.size == 10_518_300
        assert len(CL32_8) == 10_518_300
        assert CL32_8.total_algebra_blades == 1 << 40

        cl64_8 = SparseClSpace(n=64, k=8)
        assert cl64_8.size == math.comb(64, 8)
        assert cl64_8.size == 4_426_165_368
        assert cl64_8.total_algebra_blades == 1 << 72

        cl128_16 = SparseClSpace(n=128, k=16)
        assert cl128_16.size == math.comb(128, 16)
        assert cl128_16.total_algebra_blades == 1 << 144

    @pytest.mark.parametrize("n,k", [(0, 0), (16, 0), (8, 9), (-4, 2), (True, 1)])
    def test_invalid_space_parameters(self, n, k):
        with pytest.raises(ValueError):
            SparseClSpace(n=n, k=k)

    def test_exhaustive_parity_with_cl16_4(self):
        dense = ClSpace(n=16, k=4)
        sparse = SparseClSpace(n=16, k=4)
        assert sparse.size == dense.size == 1820

        for idx in range(dense.size):
            d_cfg = dense.get_by_index(idx)
            s_cfg = sparse.get_by_index(idx)
            assert d_cfg is not None and s_cfg is not None
            assert s_cfg.indices == d_cfg.indices
            assert s_cfg.bitmask == d_cfg.bitmask
            assert sparse.get_index(s_cfg) == idx
            assert sparse.rank_indices(s_cfg.indices, 16, 4) == idx
            assert sparse.unrank_index(idx, 16, 4) == d_cfg.indices

            # Bitmask lookup parity
            by_mask = sparse.lookup_by_bitmask(d_cfg.bitmask)
            assert by_mask == s_cfg

    @pytest.mark.parametrize(
        "n,k",
        [
            (32, 8),
            (64, 8),
            (128, 16),
        ],
    )
    def test_rank_unrank_bijection_high_dim(self, n, k):
        space = SparseClSpace(n=n, k=k)
        total = space.size
        test_ranks = [
            0,
            1,
            2,
            total // 7,
            total // 2,
            (total * 5) // 6,
            total - 2,
            total - 1,
        ]
        for r in test_ranks:
            indices = space.unrank_index(r, n, k)
            assert len(indices) == k
            assert tuple(sorted(indices)) == indices
            assert space.rank_indices(indices, n, k) == r

            cfg = space.get_by_index(r)
            assert cfg is not None
            assert cfg.indices == indices
            assert space.get_index(cfg) == r
            assert space.lookup_by_bitmask(cfg.bitmask) == cfg

    def test_bitmask_lookup_edge_cases(self):
        assert CL32_8.lookup_by_bitmask(-1) is None
        assert CL32_8.lookup_by_bitmask(0) is None
        assert CL32_8.lookup_by_bitmask(0b1111) is None  # only 4 bits
        assert CL32_8.lookup_by_bitmask(1 << 32) is None  # bit >= 32
        assert CL32_8.lookup_by_bitmask(True) is None

        mask_64 = (1 << 0) | (1 << 7) | (1 << 19) | (1 << 31) | (1 << 40) | (1 << 48) | (1 << 55) | (1 << 63)
        cfg_64 = SparseClSpace(64, 8).lookup_by_bitmask(mask_64)
        assert cfg_64 is not None
        assert cfg_64.indices == (0, 7, 19, 31, 40, 48, 55, 63)


class TestNeighborsAndCoordinates:
    def test_cl32_8_neighbor_counts_and_hamming(self):
        origin = CL32_8.get_by_index(0)
        assert origin is not None
        assert origin.indices == (0, 1, 2, 3, 4, 5, 6, 7)

        d0 = CL32_8.get_neighbors(origin, distance=0)
        assert d0 == [origin]

        d1 = CL32_8.get_neighbors(origin, distance=1)
        # 1 + k * (n - k) = 1 + 8 * 24 = 193
        assert len(d1) == 193
        assert len(set(d1)) == 193
        for nb in d1:
            assert CL32_8.hamming_distance(origin, nb) <= 1

        # distance=2 exact count = 1 + 8*24 + C(8,2)*C(24,2) = 193 + 28*276 = 7921
        d2 = CL32_8.get_neighbors(origin, distance=2)
        assert len(d2) == 1 + 8 * 24 + math.comb(8, 2) * math.comb(24, 2)
        assert len(set(d2)) == len(d2)
        for nb in d2:
            assert CL32_8.hamming_distance(origin, nb) <= 2

        capped = CL32_8.get_neighbors(origin, distance=2, max_results=25)
        assert len(capped) == 25

    def test_neighbor_parity_with_cl16_4(self):
        dense = ClSpace(16, 4)
        sparse = SparseClSpace(16, 4)
        d_cfg = dense.get_by_index(500)
        s_cfg = sparse.get_by_index(500)
        assert d_cfg is not None and s_cfg is not None

        d_nbs = {c.indices for c in dense.get_neighbors(d_cfg, distance=1)}
        s_nbs = {c.indices for c in sparse.get_neighbors(s_cfg, distance=1)}
        assert d_nbs == s_nbs
        assert len(s_nbs) == 1 + 4 * 12

    def test_coordinate_mapping_sorted_and_parity(self):
        dense = ClSpace(16, 4)
        sparse = SparseClSpace(16, 4)
        vec = [0.1, 0.9, 0.2, 0.85, 0.0, 0.5, 0.7, 0.3, 0.95, 0.4, 0.6, 0.15, 0.25, 0.35, 0.45, 0.55]
        d_cfg = dense.map_to_config(vec)
        s_cfg = sparse.map_to_config(vec)
        assert d_cfg is not None and s_cfg is not None
        assert s_cfg.indices == tuple(sorted(d_cfg.indices))
        assert sparse.get_index(s_cfg) is not None

        # Tie-breaking preserves smaller index first
        ties = [1.0] * 32
        tied_cfg = CL32_8.map_to_config(ties)
        assert tied_cfg is not None
        assert tied_cfg.indices == (0, 1, 2, 3, 4, 5, 6, 7)

        # Invalid coordinate inputs fail closed
        assert CL32_8.validate_coordinates([0.5] * 31) is False
        assert CL32_8.map_to_config([0.5] * 31) is None
        assert CL32_8.validate_coordinates([float("nan")] + [0.5] * 31) is False
        assert CL32_8.validate_coordinates([float("inf")] + [0.5] * 31) is False
        assert CL32_8.validate_coordinates([True] + [0.5] * 31) is False

    def test_coordinate_and_batch_parity_rejects_adversarial_types(self):
        validator = SparseHyperValidator(space=CL32_8)
        adversarial_inputs = [
            None,
            "0" * 32,
            b"0" * 32,
            bytearray(32),
            set(range(32)),
            {i: 0.1 for i in range(32)},
            ["0.1"] * 32,
            [10**400] * 32,
            [complex(0.1, 0.2)] * 32,
            [None] + [0.1] * 31,
            np.full(32, 1.0 + 0.0j, dtype=np.complex128),
            np.ones(32, dtype=bool),
            np.array(["0.1"] * 32),
            np.array([complex(1.0, 2.0)] + [0.1] * 31, dtype=object),
            np.array([True] + [0.1] * 31, dtype=object),
            np.zeros((2, 16), dtype=np.float64),
        ]

        for bad in adversarial_inputs:
            assert CL32_8.validate_coordinates(bad) is False
            assert CL32_8.map_to_config(bad) is None
            res = validator.validate(
                ValidationRequest(agent_id="adv", decision_vector=bad)
            )
            assert res.is_valid is False
            assert res.constraints.failed == ["mapping_failed"]

        # Batch parity for 2D ndarrays of disallowed dtypes (complex, bool, string)
        for bad_2d in (
            np.full((3, 32), 1.0 + 0.0j, dtype=np.complex128),
            np.ones((3, 32), dtype=bool),
            np.array([["0.1"] * 32, ["0.2"] * 32]),
        ):
            assert CL32_8.map_batch_to_configs(bad_2d) == [None] * len(bad_2d)
            for row in bad_2d:
                assert CL32_8.validate_coordinates(row) is False
                assert CL32_8.map_to_config(row) is None

        # Mixed sequence batch parity with single-row validate_coordinates / map_to_config
        mixed_batch = [
            [float(i) for i in range(32)],
            bytearray(32),
            set(range(32)),
            ["0.1"] * 32,
            [10**400] * 32,
            np.full(32, 1.0 + 0.0j, dtype=np.complex128),
            np.array([0.1 * i for i in range(32)], dtype=object),
        ]
        batch_out = CL32_8.map_batch_to_configs(mixed_batch)
        single_out = [CL32_8.map_to_config(r) for r in mixed_batch]
        assert batch_out == single_out
        assert batch_out[0] is not None
        assert batch_out[1:6] == [None, None, None, None, None]
        assert batch_out[6] is not None
        assert batch_out[6].indices == tuple(range(24, 32))

    def test_iter_range_sample_and_subspace(self):
        window = list(CL32_8.iter_range(1000, 1025))
        assert len(window) == 25
        for offset, cfg in enumerate(window):
            assert CL32_8.get_index(cfg) == 1000 + offset
            assert cfg == CL32_8.get_by_index(1000 + offset)

        s1 = CL32_8.sample_configs(10, seed=42)
        s2 = CL32_8.sample_configs(10, seed=42)
        assert s1 == s2
        assert len(set(s1)) == 10

        sub = CL32_8.get_subspace(16, 4)
        assert sub.size == 1820
        with pytest.raises(ValueError):
            CL32_8.get_subspace(33, 8)
        with pytest.raises(ValueError):
            CL32_8.get_subspace(16, 9)


class TestGeneralizedConstraintSystemAndValidator:
    def test_oom_guard_on_cl32_8_and_streaming_range(self):
        gcs = GeneralizedConstraintSystem(space=CL32_8)
        assert CL32_8.size > LARGE_SPACE_MATERIALIZATION_LIMIT

        with pytest.raises(ValueError, match="OOM guard"):
            gcs.validate_all()
        with pytest.raises(ValueError, match="OOM guard"):
            gcs.get_valid_configs()
        with pytest.raises(ValueError, match="OOM guard"):
            gcs.get_top_configs()

        # Bounded streaming works cleanly
        gcs.add_dynamic_constraint("no_dim_0", {"excludes": [0]})
        range_res = gcs.validate_range(0, 50)
        assert len(range_res) == 50
        for cfg, res in range_res.items():
            if 0 in cfg.indices:
                assert "no_dim_0" in res.failed
            else:
                assert not res.failed

    def test_small_space_full_validation(self):
        small_space = SparseClSpace(n=16, k=4)
        gcs = GeneralizedConstraintSystem(space=small_space)
        all_res = gcs.validate_all()
        assert len(all_res) == 1820
        valid = gcs.get_valid_configs()
        assert len(valid) == 1820
        top = gcs.get_top_configs(5)
        assert len(top) == 5

    def test_sparse_hyper_validator_fail_closed_and_certificates(self):
        gcs = GeneralizedConstraintSystem(space=CL32_8)
        gcs.add_dynamic_constraint("block_dim_31", {"excludes": [31]})
        validator = SparseHyperValidator(space=CL32_8, constraints=gcs)

        # Valid 32D vector avoiding dim 31
        valid_vec = [float(i) for i in range(31)] + [-10.0]
        req_valid = ValidationRequest(agent_id="agent_alpha", decision_vector=valid_vec)
        res_valid, cert_json = validator.validate_with_certificate(req_valid)

        assert res_valid.is_valid is True
        assert res_valid.config is not None
        assert res_valid.config.indices == (23, 24, 25, 26, 27, 28, 29, 30)
        cert = json.loads(cert_json)
        assert cert["validator"]["name"] == "SparseHyperValidator"
        assert cert["validator"]["space"] == "Cl(32,8)"
        assert cert["validator"]["total_states"] == 10_518_300
        assert cert["result"]["is_valid"] is True

        # Decision hitting excluded dim 31 fails closed
        blocked_vec = [float(i) for i in range(32)]
        res_blocked = validator.validate(
            ValidationRequest(agent_id="agent_beta", decision_vector=blocked_vec)
        )
        assert res_blocked.is_valid is False
        assert "block_dim_31" in res_blocked.constraints.failed

        # Wrong dimension, NaN, Inf, bool all fail closed
        bad_vectors = [
            [0.5] * 16,
            [float("nan")] + [0.1] * 31,
            [float("inf")] + [0.1] * 31,
            [True] + [0.1] * 31,
        ]
        batch_reqs = [
            ValidationRequest(agent_id=f"bad_{i}", decision_vector=v)
            for i, v in enumerate(bad_vectors)
        ]
        batch_res = validator.validate_batch(batch_reqs)
        assert all(not r.is_valid for r in batch_res)
        assert all(r.constraints.failed == ["mapping_failed"] for r in batch_res)

        stats = validator.get_stats()
        assert stats["total_validations"] == 6
        assert stats["valid_count"] == 1
        assert stats["invalid_count"] == 5

        validator.reset_stats()
        assert validator.get_stats()["total_validations"] == 0

    def test_memory_budget_under_50mb(self):
        tracemalloc.start()
        try:
            space = SparseClSpace(n=32, k=8)
            validator = SparseHyperValidator(space=space)
            base_vec = [float(i) / 32.0 for i in range(32)]
            for step in range(1000):
                vec = list(base_vec)
                vec[step % 32] += 2.0
                res = validator.validate(
                    ValidationRequest(agent_id="mem_test", decision_vector=vec)
                )
                assert res.is_valid is True
                if step % 100 == 0 and res.config is not None:
                    nbs = space.get_neighbors(res.config, distance=1)
                    assert len(nbs) == 193

            _, peak_bytes = tracemalloc.get_traced_memory()
            assert peak_bytes < 50 * 1024 * 1024
        finally:
            tracemalloc.stop()
