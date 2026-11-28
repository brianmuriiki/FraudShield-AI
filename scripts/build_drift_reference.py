#!/usr/bin/env python3
"""Generate FraudShield's compact drift baseline from the training notebook split.

Requires the ignored PaySim source CSV and the trusted checked-in model artifacts.
Only summary counts/boundaries are written; source rows and labels are not copied.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import settings  # noqa: E402
from app.services.ml_service import MLService  # noqa: E402
from app.utils.feature_processing import FEATURE_ORDER  # noqa: E402

USECOLS = ["step", "type", "amount", "oldbalanceOrg", "oldbalanceDest"]
CHUNK_SIZE = 250_000
MAX_QUANTILE_SAMPLE = 200_000


def _quantile_from_counts(counts: dict[int, int], total: int, q: float) -> float:
    """Match pandas' linear quantile exactly for a small discrete step column."""
    lower_rank = q * (total - 1)
    lo, hi = math.floor(lower_rank), math.ceil(lower_rank)
    wanted = {lo, hi}
    found: dict[int, int] = {}
    cumulative = 0
    for value, count in sorted(counts.items()):
        next_cumulative = cumulative + count
        for rank in wanted:
            if cumulative <= rank < next_cumulative:
                found[rank] = value
        cumulative = next_cumulative
    if len(wanted) == 1:
        return float(found[lo])
    fraction = lower_rank - lo
    return float(found[lo] + (found[hi] - found[lo]) * fraction)


def _feature_frame(chunk: pd.DataFrame) -> np.ndarray:
    kinds = chunk["type"].astype(str).to_numpy()
    numeric = chunk[["step", "amount", "oldbalanceOrg", "oldbalanceDest"]].to_numpy(dtype=np.float64)
    one_hot = np.column_stack([kinds == name.removeprefix("type_") for name in FEATURE_ORDER[4:]]).astype(np.float64)
    return np.column_stack((numeric, one_hot))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def generate(source: Path, output: Path) -> dict:
    if not source.is_file():
        raise FileNotFoundError(f"PaySim source CSV not found: {source}")
    counts: dict[int, int] = {}
    row_count = 0
    for chunk in pd.read_csv(source, usecols=["step"], chunksize=CHUNK_SIZE):
        values = chunk["step"].value_counts(sort=False)
        for value, count in values.items():
            key = int(value)
            counts[key] = counts.get(key, 0) + int(count)
        row_count += len(chunk)
    train_end = _quantile_from_counts(counts, row_count, .70)
    validation_end = _quantile_from_counts(counts, row_count, .85)
    train_rows = sum(count for step, count in counts.items() if step <= train_end)
    validation_rows = sum(count for step, count in counts.items() if train_end < step <= validation_end)
    stride = max(1, math.ceil(train_rows / MAX_QUANTILE_SAMPLE))
    sample_parts: list[np.ndarray] = []
    probabilities: list[np.ndarray] = []
    model = MLService(settings.MODEL_DIR, settings.APPROVED_THRESHOLD)
    model.load()
    if not model.loaded:
        raise RuntimeError(f"Trusted model artifacts could not be loaded: {model.error}")

    train_seen = 0
    for chunk in pd.read_csv(source, usecols=USECOLS, chunksize=CHUNK_SIZE):
        step = chunk["step"].to_numpy()
        train_mask = step <= train_end
        if train_mask.any():
            train_chunk = chunk.loc[train_mask]
            local_positions = np.arange(train_seen, train_seen + len(train_chunk))
            select_positions = np.flatnonzero(local_positions % stride == 0)
            if select_positions.size:
                sampled = train_chunk.iloc[select_positions]
                sample_parts.append(_feature_frame(sampled))
            train_seen += len(train_chunk)
        validation_mask = (step > train_end) & (step <= validation_end)
        if validation_mask.any():
            x_validation = _feature_frame(chunk.loc[validation_mask])
            probabilities.append(model.calibrated_model.predict_proba(x_validation)[:, model.positive_index])

    sample = np.concatenate(sample_parts, axis=0)
    if len(sample) > MAX_QUANTILE_SAMPLE:
        sample = sample[:MAX_QUANTILE_SAMPLE]
    boundaries: dict[str, list[float]] = {}
    for index, name in enumerate(FEATURE_ORDER):
        if name.startswith("type_"):
            boundaries[name] = [0.5]
        else:
            quantiles = np.quantile(sample[:, index], np.linspace(.1, .9, 9))
            boundaries[name] = sorted({float(v) for v in quantiles if math.isfinite(float(v))})

    reference_counts = {name: np.zeros(len(boundaries[name]) + 1, dtype=np.int64) for name in FEATURE_ORDER}
    train_seen = 0
    for chunk in pd.read_csv(source, usecols=USECOLS, chunksize=CHUNK_SIZE):
        train_chunk = chunk.loc[chunk["step"] <= train_end]
        if train_chunk.empty:
            continue
        values = _feature_frame(train_chunk)
        for index, name in enumerate(FEATURE_ORDER):
            reference_counts[name] += np.histogram(
                values[:, index], bins=np.concatenate(([-np.inf], boundaries[name], [np.inf]))
            )[0]
        train_seen += len(train_chunk)

    score_boundaries = [float(v) for v in np.linspace(.05, .95, 19)]
    validation_scores = np.concatenate(probabilities)
    score_counts = np.histogram(validation_scores, bins=np.concatenate(([-np.inf], score_boundaries, [np.inf])))[0]
    feature_payload = {
        name: {
            "boundaries": boundaries[name],
            "counts": reference_counts[name].astype(int).tolist(),
            "sample_size": int(reference_counts[name].sum()),
        }
        for name in FEATURE_ORDER
    }
    source_hash = _sha256(source)
    result = {
        "schema_version": 1,
        "reference_id": f"paysim_train_step_le_{train_end:g}_{source_hash[:12]}",
        "reference_description": "PaySim training split from the model notebook (step <= 70th percentile); one-hot features use the backend's canonical model feature order. Prediction distribution uses the out-of-time validation split (70th < step <= 85th percentile).",
        "source_dataset": "PaySim Synthetic Mobile Money Dataset",
        "source_sha256": source_hash,
        "feature_order": FEATURE_ORDER,
        "training_split": {"step_max_inclusive": train_end, "row_count": train_seen, "quantile_sample_rows": int(len(sample)), "quantile_sampling": f"systematic every {stride} training rows"},
        "validation_split": {"step_min_exclusive": train_end, "step_max_inclusive": validation_end, "row_count": validation_rows},
        "threshold": model.threshold,
        "features": feature_payload,
        "prediction": {
            "score_boundaries": score_boundaries,
            "score_counts": score_counts.astype(int).tolist(),
            "sample_size": int(len(validation_scores)),
            "alert_rate": float(np.mean(validation_scores >= model.threshold)),
            "score_source": "calibrated model predictions on the notebook's out-of-time validation split",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT / "data/raw/PS_20174392719_1491204439457_log.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "models/fraudshield_drift_reference.json")
    args = parser.parse_args()
    baseline = generate(args.source, args.output)
    print(json.dumps({"reference_id": baseline["reference_id"], "training_rows": baseline["training_split"]["row_count"], "validation_rows": baseline["validation_split"]["row_count"], "output": str(args.output)}, indent=2))
