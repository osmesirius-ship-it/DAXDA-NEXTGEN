# DAXDA — Giza Structural Discovery Engine

An isolated experimental benchmark for registering independently acquired structural measurements, encoding each observation as a seven-vector, detecting cross-modal residual anomalies, and emitting reproducible computation receipts. It does not modify the frozen DAXDA baseline.

## Evidence boundary

The included fixture is **simulated toy data**, not a Great Pyramid survey, archaeological reconstruction, or discovery. No corridor dimensions, pyramid coordinates, material properties, tomography, radar, ultrasound, or resistivity measurements are bundled. The engine cannot establish an undiscovered space from geometry alone.

Before using this against the North Face Corridor/Chevron benchmark, provide measured datasets with source provenance, acquisition geometry, calibration, uncertainty, and independently sourced known-feature geometry. Each instrument's signal must be calibrated so positive residuals have a consistent interpretation; the current engine only reports signed standardized anomalies and does not infer a void or connection. The “known” feature map is supplied input, not a finding of this program.

## Pipeline implemented

1. Validate measurements and their provenance; refuse missing or malformed observations.
2. Register coordinates to the common frame using per-modality rigid yaw and translation.
3. Encode position, orientation, and calibrated residual in the documented `Cl(7,0)` grade-one vector basis. The geometric product helper computes the Euclidean Clifford product in blade-mask form.
4. Fuse standardized residuals by inverse-variance weighting in common voxels.
5. Require at least two distinct modalities, matching residual signs, and a configurable absolute z-score threshold in every modality to emit an anomaly voxel. Record weak or conflicting signals as rejected candidates with contradiction reasons.
6. Distinguish an anomaly inside supplied known-feature bounds from an unresolved anomaly. Reconstruct only axis-aligned candidate bounds from face-connected voxels and label them as hypotheses, not structures.
7. Preserve per-voxel uncertainty, provenance, source-file and canonical payload hashes.

The reported modality count is corroboration, **not** a calibrated probability. No posterior confidence, hidden-chamber label, or spatial connection is produced. “Additional measurements” lists supported modalities absent from the dataset; it is not an acquisition prescription. No independent validation or falsification of a real archaeological hypothesis is claimed.

## Run

```bash
python CL16_4_GIZA_STRUCTURAL_DISCOVERY_ENGINE/run_giza_discovery.py \
  CL16_4_GIZA_STRUCTURAL_DISCOVERY_ENGINE/fixtures/simulated_multimodal_observations.json
```

Provide a JSON input following the fixture's schema for other datasets. Use `data_status: "measured"` only with non-empty provenance. Output receipts are deterministic for the same JSON content; the file hash additionally binds the exact input file bytes.

## First benchmark gate

The intended first study is a blind North Face Corridor reconstruction with the Chevron represented from cited survey data and independently acquired measurements. Pre-register train/reference and held-out observations; quantify orientation, dimensions, uncertainty, known-stone false positives, cross-modal agreement, and alternative explanations. Until those sourced data and independent comparisons exist, the current result is only software-path verification on synthetic input.
