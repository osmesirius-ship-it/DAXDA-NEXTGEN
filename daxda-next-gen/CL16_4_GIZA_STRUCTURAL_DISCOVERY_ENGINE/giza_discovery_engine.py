# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""Deterministic, evidence-gated multimodal structural anomaly benchmark."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

SUPPORTED_MODALITIES = {
    "muon_tomography",
    "radar",
    "ultrasound",
    "electrical_resistivity",
}
SEVEN_VECTOR_BASIS = (
    "x_position",
    "y_position",
    "z_position",
    "x_orientation",
    "y_orientation",
    "z_orientation",
    "calibrated_signal",
)


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _seal_result(result: Dict[str, Any]) -> None:
    payload = {key: value for key, value in result.items() if key != "computation_receipt"}
    result["computation_receipt"]["result_payload_sha256"] = canonical_sha256(payload)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def _vector3(value: Any, field: str) -> Tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{field} must contain exactly three numbers")
    return tuple(_finite_number(part, f"{field}[{index}]") for index, part in enumerate(value))  # type: ignore[return-value]


def cl70_geometric_product(
    left: Sequence[float], right: Sequence[float]
) -> Dict[int, float]:
    """Return the Cl(7,0) geometric product as blade-mask coefficients."""
    if len(left) != 7 or len(right) != 7:
        raise ValueError("Cl(7,0) vectors must each have seven components")
    a = [_finite_number(value, "left vector component") for value in left]
    b = [_finite_number(value, "right vector component") for value in right]
    result: Dict[int, float] = defaultdict(float)
    for i, a_i in enumerate(a):
        if a_i == 0:
            continue
        for j, b_j in enumerate(b):
            if b_j == 0:
                continue
            sign = -1.0 if sum(((1 << i) >> k) & 1 for k in range(j + 1, 7)) % 2 else 1.0
            result[(1 << i) ^ (1 << j)] += sign * a_i * b_j
    return {blade: coefficient for blade, coefficient in sorted(result.items()) if coefficient}


@dataclass(frozen=True)
class RegisteredObservation:
    observation_id: str
    modality: str
    source_record_id: str
    coordinate: Tuple[float, float, float]
    orientation: Tuple[float, float, float]
    residual: float
    uncertainty: float
    z_score: float
    seven_vector: Tuple[float, float, float, float, float, float, float]


def _transform_coordinate(
    coordinate: Tuple[float, float, float], transform: Mapping[str, Any]
) -> Tuple[float, float, float]:
    translation = _vector3(transform.get("translation_m", [0.0, 0.0, 0.0]), "translation_m")
    yaw = _finite_number(transform.get("yaw_rad", 0.0), "yaw_rad")
    x, y, z = coordinate
    cosine, sine = math.cos(yaw), math.sin(yaw)
    return (
        cosine * x - sine * y + translation[0],
        sine * x + cosine * y + translation[1],
        z + translation[2],
    )


def _known_feature_at(
    coordinate: Tuple[float, float, float], features: Iterable[Mapping[str, Any]]
) -> str | None:
    for feature in features:
        bounds = feature.get("bounds_m")
        if not isinstance(bounds, Mapping):
            raise ValueError("known feature bounds_m must be an object")
        lower = _vector3(bounds.get("min"), "known feature bounds_m.min")
        upper = _vector3(bounds.get("max"), "known feature bounds_m.max")
        if any(low > high for low, high in zip(lower, upper)):
            raise ValueError("known feature bounds must be ordered min to max")
        if all(low <= point <= high for point, low, high in zip(coordinate, lower, upper)):
            return str(feature.get("feature_id", "unspecified_known_feature"))
    return None


def analyze_dataset(dataset: Mapping[str, Any]) -> Dict[str, Any]:
    """Align observations, encode seven-vectors, fuse independent modalities, and receipt."""
    data_status = dataset.get("data_status")
    if data_status not in {"measured", "simulated"}:
        raise ValueError("data_status must be 'measured' or 'simulated'")
    if data_status == "measured" and not dataset.get("provenance"):
        raise ValueError("measured datasets require source provenance")
    provenance = dataset.get("provenance")
    if not isinstance(provenance, list) or not provenance:
        raise ValueError("provenance must be a non-empty list")
    if any(not isinstance(item, Mapping) for item in provenance):
        raise ValueError("each provenance entry must be an object")
    provenance_record_ids = {
        record_id
        for item in provenance
        for record_id in item.get("source_record_ids", [])
    }
    if data_status == "measured":
        for item in provenance:
            digest = item.get("sha256")
            if not isinstance(item.get("source_id"), str) or not item.get("source_id"):
                raise ValueError("measured provenance entries require source_id")
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
                raise ValueError("measured provenance entries require a SHA-256 source hash")

    observations = dataset.get("observations")
    if not isinstance(observations, list) or not observations:
        raise ValueError("observations must be a non-empty list; analysis refuses to infer without data")

    alignment = dataset.get("alignment", {})
    if not isinstance(alignment, Mapping):
        raise ValueError("alignment must map modalities to rigid transforms")
    known_features = dataset.get("known_features", [])
    if not isinstance(known_features, list):
        raise ValueError("known_features must be a list")
    spatial_scale = _finite_number(dataset.get("spatial_scale_m", 1.0), "spatial_scale_m")
    signal_scale = _finite_number(dataset.get("signal_scale", 1.0), "signal_scale")
    voxel_size = _finite_number(dataset.get("voxel_size_m", 0.5), "voxel_size_m")
    threshold = _finite_number(dataset.get("z_threshold", 3.0), "z_threshold")
    minimum_modalities = dataset.get("minimum_independent_modalities", 2)
    if spatial_scale <= 0 or signal_scale <= 0 or voxel_size <= 0 or threshold <= 0:
        raise ValueError("scales, voxel_size_m, and z_threshold must be positive")
    if isinstance(minimum_modalities, bool) or not isinstance(minimum_modalities, int) or minimum_modalities < 2:
        raise ValueError("minimum_independent_modalities must be an integer of at least two")

    registered: List[RegisteredObservation] = []
    seen_ids = set()
    for row in observations:
        if not isinstance(row, Mapping):
            raise ValueError("each observation must be an object")
        observation_id = row.get("observation_id")
        modality = row.get("modality")
        source_record_id = row.get("source_record_id")
        if not isinstance(observation_id, str) or not observation_id:
            raise ValueError("each observation requires an observation_id")
        if observation_id in seen_ids:
            raise ValueError(f"duplicate observation_id: {observation_id}")
        seen_ids.add(observation_id)
        if modality not in SUPPORTED_MODALITIES:
            raise ValueError(f"unsupported modality: {modality}")
        if not isinstance(source_record_id, str) or not source_record_id:
            raise ValueError(f"{observation_id} requires source_record_id")
        if source_record_id not in provenance_record_ids:
            raise ValueError(f"{observation_id} source_record_id is not bound to provenance")
        coordinate = _vector3(row.get("coordinate_m"), f"{observation_id}.coordinate_m")
        orientation = _vector3(row.get("orientation"), f"{observation_id}.orientation")
        orientation_length = math.sqrt(sum(component * component for component in orientation))
        if orientation_length == 0:
            raise ValueError(f"{observation_id}.orientation must be non-zero")
        orientation = tuple(component / orientation_length for component in orientation)
        expected = _finite_number(row.get("expected"), f"{observation_id}.expected")
        measured = _finite_number(row.get("value"), f"{observation_id}.value")
        uncertainty = _finite_number(row.get("uncertainty"), f"{observation_id}.uncertainty")
        if uncertainty <= 0:
            raise ValueError(f"{observation_id}.uncertainty must be positive")
        transform = alignment.get(modality, {})
        if not isinstance(transform, Mapping):
            raise ValueError(f"alignment for {modality} must be an object")
        registered_coordinate = _transform_coordinate(coordinate, transform)
        yaw = _finite_number(transform.get("yaw_rad", 0.0), "yaw_rad")
        cosine, sine = math.cos(yaw), math.sin(yaw)
        orientation = (
            cosine * orientation[0] - sine * orientation[1],
            sine * orientation[0] + cosine * orientation[1],
            orientation[2],
        )
        residual = measured - expected
        z_score = residual / uncertainty
        seven_vector = (
            *(component / spatial_scale for component in registered_coordinate),
            *orientation,
            residual / signal_scale,
        )
        registered.append(
            RegisteredObservation(
                observation_id=observation_id,
                modality=modality,
                source_record_id=source_record_id,
                coordinate=registered_coordinate,
                orientation=orientation,
                residual=residual,
                uncertainty=uncertainty,
                z_score=z_score,
                seven_vector=seven_vector,
            )
        )

    cells: Dict[Tuple[int, int, int], List[RegisteredObservation]] = defaultdict(list)
    for observation in registered:
        cell = tuple(math.floor(value / voxel_size) for value in observation.coordinate)
        cells[cell].append(observation)

    fused = []
    rejected_candidates = []
    for cell, readings in sorted(cells.items()):
        by_modality: Dict[str, List[RegisteredObservation]] = defaultdict(list)
        for reading in readings:
            by_modality[reading.modality].append(reading)
        modal_uncertainties = {
            modality: 1 / math.sqrt(sum(1 / item.uncertainty**2 for item in items))
            for modality, items in by_modality.items()
        }
        modal_z = {
            modality: (
                sum(item.residual / item.uncertainty**2 for item in items)
                / sum(1 / item.uncertainty**2 for item in items)
            ) / modal_uncertainties[modality]
            for modality, items in sorted(by_modality.items())
        }
        weights = {
            modality: sum(1 / item.uncertainty**2 for item in items)
            for modality, items in by_modality.items()
        }
        combined_z = sum(
            modal_z[key] * math.sqrt(weights[key]) for key in modal_z
        ) / math.sqrt(sum(weights.values()))
        directional_conflict = len({value > 0 for value in modal_z.values()}) > 1
        if len(modal_z) < minimum_modalities:
            if max(abs(value) for value in modal_z.values()) >= threshold:
                rejected_candidates.append(
                    {
                        "voxel": list(cell),
                        "modalities": modal_z,
                        "combined_z_score": round(combined_z, 6),
                        "contradiction_status": "insufficient_independent_modalities",
                    }
                )
            continue
        if directional_conflict:
            rejected_candidates.append(
                {
                    "voxel": list(cell),
                    "modalities": modal_z,
                    "combined_z_score": round(combined_z, 6),
                    "contradiction_status": "cross_modal_sign_conflict",
                }
            )
            continue
        if abs(combined_z) < threshold:
            if max(abs(value) for value in modal_z.values()) >= threshold:
                rejected_candidates.append(
                    {
                        "voxel": list(cell),
                        "modalities": modal_z,
                        "combined_z_score": round(combined_z, 6),
                        "contradiction_status": "fused_signal_below_threshold",
                    }
                )
            continue
        under_threshold_modalities = [
            modality for modality, value in modal_z.items() if abs(value) < threshold
        ]
        if under_threshold_modalities:
            rejected_candidates.append(
                {
                    "voxel": list(cell),
                    "modalities": modal_z,
                    "combined_z_score": round(combined_z, 6),
                    "contradiction_status": "independent_modality_below_threshold",
                    "under_threshold_modalities": under_threshold_modalities,
                }
            )
            continue
        center = tuple((index + 0.5) * voxel_size for index in cell)
        known_feature = _known_feature_at(center, known_features)
        fused.append(
            {
                "voxel": list(cell),
                "center_m": [round(value, 6) for value in center],
                "modalities": modal_z,
                "independent_modality_count": len(modal_z),
                "combined_z_score": round(combined_z, 6),
                "combined_standard_uncertainty": round(1 / math.sqrt(sum(weights.values())), 6),
                "evidence_class": "known_structure_deviation" if known_feature else "unresolved_anomaly",
                "known_feature_id": known_feature,
                "hypothesis_status": "cross_modal_measurement_anomaly_candidate",
                "contradiction_tests": {
                    "independent_modalities_agree_in_sign": True,
                    "each_modality_exceeds_absolute_z_threshold": True,
                    "known_feature_overlap": known_feature is not None,
                    "structural_interpretation_established": False,
                },
            }
        )

    anomaly_cells = {tuple(item["voxel"]): item for item in fused}
    components = []
    remaining = set(anomaly_cells)
    while remaining:
        start = min(remaining)
        remaining.remove(start)
        queue = deque([start])
        component = []
        while queue:
            cell = queue.popleft()
            component.append(cell)
            for axis in range(3):
                for step in (-1, 1):
                    neighbor = list(cell)
                    neighbor[axis] += step
                    neighbor_tuple = tuple(neighbor)
                    if neighbor_tuple in remaining:
                        remaining.remove(neighbor_tuple)
                        queue.append(neighbor_tuple)
        centers = [anomaly_cells[cell]["center_m"] for cell in component]
        modalities = sorted({key for cell in component for key in anomaly_cells[cell]["modalities"]})
        components.append(
            {
                "voxel_count": len(component),
                "bounds_m": {
                    "min": [round(min(point[axis] for point in centers) - voxel_size / 2, 6) for axis in range(3)],
                    "max": [round(max(point[axis] for point in centers) + voxel_size / 2, 6) for axis in range(3)],
                },
                "extent_m": [round((max(point[axis] for point in centers) - min(point[axis] for point in centers)) + voxel_size, 6) for axis in range(3)],
                "supporting_modalities": modalities,
                "status": "cross_modal_anomaly_candidate",
                "hypothesis_status": "candidate_bounds_only; structural identity unestablished",
                "interpretation": "Not identified as a chamber, corridor, or connection by this computation.",
            }
        )
    components.sort(key=lambda item: (item["bounds_m"]["min"], item["voxel_count"]))

    result = {
        "engine": "DAXDA_GIZA_STRUCTURAL_DISCOVERY_ENGINE",
        "engine_version": "0.1.0",
        "evidence_tier": "T1" if data_status == "simulated" else "T1_PENDING_EXTERNAL_VALIDATION",
        "data_status": data_status,
        "dataset_id": dataset.get("dataset_id", "unnamed_dataset"),
        "coordinate_system": dataset.get("coordinate_system", "unspecified"),
        "seven_vector_basis": list(SEVEN_VECTOR_BASIS),
        "input_observation_count": len(registered),
        "registered_observation_count": len(registered),
        "registered_observations": [
            {
                "observation_id": item.observation_id,
                "source_record_id": item.source_record_id,
                "modality": item.modality,
                "coordinate_m": [round(value, 9) for value in item.coordinate],
                "uncertainty": item.uncertainty,
                "z_score": round(item.z_score, 9),
                "cl70_vector": [round(value, 9) for value in item.seven_vector],
                "cl70_self_product": {
                    str(blade): round(value, 9)
                    for blade, value in cl70_geometric_product(item.seven_vector, item.seven_vector).items()
                },
            }
            for item in registered
        ],
        "anomaly_voxel_count": len(fused),
        "anomaly_voxels": fused,
        "rejected_anomaly_candidates": rejected_candidates,
        "candidate_reconstructions": components,
        "uncertainty_and_limits": {
            "per_observation_uncertainty": "Input standard uncertainty propagated by inverse-variance weighted fusion.",
            "cross_modal_support": "Distinct modality count; not a calibrated probability.",
            "confidence": "No posterior probability is reported. Independent calibration and blind validation are required.",
            "connectivity": "No connection between spaces is inferred from spatial proximity.",
            "additional_measurements": sorted(SUPPORTED_MODALITIES - {item.modality for item in registered}),
        },
        "source_provenance": provenance,
    }
    result["computation_receipt"] = {
        "input_canonical_sha256": canonical_sha256(dataset),
        "algorithm": "inverse-variance fusion of calibrated residual z-scores in registered voxels; 6-neighbor components",
        "deterministic": True,
    }
    _seal_result(result)
    return result


def analyze_file(path: Path) -> Dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        dataset = json.load(stream)
    if not isinstance(dataset, dict):
        raise ValueError("dataset JSON must contain an object")
    result = analyze_dataset(dataset)
    result["computation_receipt"]["input_file_sha256"] = file_sha256(path)
    _seal_result(result)
    return result
