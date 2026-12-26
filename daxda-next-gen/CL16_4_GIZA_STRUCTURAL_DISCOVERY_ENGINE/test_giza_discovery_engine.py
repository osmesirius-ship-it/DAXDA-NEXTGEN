# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

from __future__ import annotations

import copy
import json
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from giza_discovery_engine import analyze_dataset, analyze_file, cl70_geometric_product

FIXTURE = HERE / "fixtures" / "simulated_multimodal_observations.json"


def test_synthetic_fixture_is_reproducible_and_refuses_archaeological_claims() -> None:
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    first = analyze_dataset(dataset)
    second = analyze_dataset(copy.deepcopy(dataset))

    assert first == second
    assert first["data_status"] == "simulated"
    assert first["input_observation_count"] == 4
    assert first["anomaly_voxel_count"] == 1
    candidate = first["candidate_reconstructions"][0]
    assert candidate["status"] == "cross_modal_anomaly_candidate"
    assert candidate["extent_m"] == [0.5, 0.5, 0.5]
    assert "Not identified as a chamber" in candidate["interpretation"]


def test_known_feature_needs_no_anomaly_and_never_becomes_a_void_candidate() -> None:
    result = analyze_file(FIXTURE)
    assert result["anomaly_voxel_count"] == 1
    assert result["candidate_reconstructions"][0]["supporting_modalities"] == [
        "muon_tomography",
        "radar",
    ]
    assert result["computation_receipt"]["input_file_sha256"]
    assert result["computation_receipt"]["result_payload_sha256"]

    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for observation in dataset["observations"][2:]:
        observation["coordinate_m"] = [0.25, 0.25, 0.25]
    known_anomaly = analyze_dataset(dataset)
    assert known_anomaly["anomaly_voxels"][0]["evidence_class"] == "known_structure_deviation"


def test_modality_alignment_registers_coordinates_before_voxel_fusion() -> None:
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["observations"][3]["coordinate_m"] = [1.75, 1.25, 1.25]
    dataset["alignment"]["radar"]["translation_m"] = [-0.5, 0.0, 0.0]
    result = analyze_dataset(dataset)
    assert result["anomaly_voxel_count"] == 1
    assert result["registered_observations"][2]["coordinate_m"] == result["registered_observations"][3]["coordinate_m"]


def test_measured_data_without_provenance_or_data_refuses_to_run() -> None:
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["data_status"] = "measured"
    dataset["provenance"] = []
    with pytest.raises(ValueError, match="require source provenance"):
        analyze_dataset(dataset)
    dataset["provenance"] = [
        {
            "source_id": "survey-file",
            "sha256": "0" * 64,
            "source_record_ids": ["record-1"],
        }
    ]
    dataset["observations"] = []
    with pytest.raises(ValueError, match="refuses to infer without data"):
        analyze_dataset(dataset)


def test_single_modality_and_subthreshold_residuals_are_not_promoted() -> None:
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["observations"] = dataset["observations"][2:3]
    assert analyze_dataset(dataset)["anomaly_voxel_count"] == 0

    one_modality_reading = dataset["observations"][0]
    dataset["observations"] = [
        copy.deepcopy(one_modality_reading),
        copy.deepcopy(one_modality_reading),
    ]
    dataset["observations"][1]["observation_id"] = "same-modality-duplicate"
    assert analyze_dataset(dataset)["anomaly_voxel_count"] == 0


def test_opposing_modalities_are_recorded_as_a_contradiction() -> None:
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["observations"][3]["value"] = -0.8
    result = analyze_dataset(dataset)
    assert result["anomaly_voxel_count"] == 0
    assert result["rejected_anomaly_candidates"][0]["contradiction_status"] == "cross_modal_sign_conflict"


def test_cl70_geometric_product_obeys_euclidean_anticommutation() -> None:
    e1, e2 = [1.0] + [0.0] * 6, [0.0, 1.0] + [0.0] * 5
    assert cl70_geometric_product(e1, e1) == {0: 1.0}
    assert cl70_geometric_product(e1, e2) == {3: 1.0}
    assert cl70_geometric_product(e2, e1) == {3: -1.0}
    assert cl70_geometric_product(e1, e2)[3] + cl70_geometric_product(e2, e1)[3] == 0
