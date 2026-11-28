"""Windowed, persisted data/prediction drift monitoring.

The compact reference file is generated from the project's PaySim train/test split.
Raw reference data is never loaded by this service.
"""
import json
import logging
import math
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import numpy as np
from scipy.stats import chisquare
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import InvestigationOutcome, PRED_SUSPICIOUS
from app.database.session import SessionLocal
from app.models.investigation import Investigation
from app.models.monitoring import ModelMonitoringRun
from app.models.transaction import Transaction
from app.utils.feature_processing import FEATURE_ORDER

logger = logging.getLogger(__name__)
_CONFIRMED = InvestigationOutcome.CONFIRMED_FRAUD.value
_LEGITIMATE = InvestigationOutcome.LEGITIMATE.value


def population_stability_index(reference_counts: Iterable[int], current_counts: Iterable[int]) -> float:
    """PSI with small additive smoothing so empty bins remain finite."""
    ref = np.asarray(list(reference_counts), dtype=float)
    cur = np.asarray(list(current_counts), dtype=float)
    if ref.ndim != 1 or cur.ndim != 1 or ref.size == 0 or ref.size != cur.size:
        raise ValueError("Reference and current histograms must have the same non-empty shape")
    if not np.isfinite(ref).all() or not np.isfinite(cur).all() or (ref < 0).any() or (cur < 0).any():
        raise ValueError("Histogram counts must be finite and non-negative")
    if ref.sum() == 0 or cur.sum() == 0:
        raise ValueError("PSI requires non-empty reference and current samples")
    epsilon = 0.5
    expected = (ref + epsilon) / (ref.sum() + epsilon * ref.size)
    observed = (cur + epsilon) / (cur.sum() + epsilon * cur.size)
    return float(np.sum((observed - expected) * np.log(observed / expected)))


def _histogram(values: Iterable[float], boundaries: Iterable[float]) -> tuple[list[int], int, int]:
    data = np.asarray(list(values), dtype=float)
    valid = data[np.isfinite(data)]
    bins = np.asarray(list(boundaries), dtype=float)
    if bins.size and not np.isfinite(bins).all():
        raise ValueError("Histogram boundaries must be finite")
    return np.histogram(valid, bins=np.concatenate(([-np.inf], bins, [np.inf])))[0].astype(int).tolist(), int(valid.size), int(data.size - valid.size)


def _level(psi: float, warning: float, critical: float) -> str:
    if psi >= critical:
        return "critical"
    if psi >= warning:
        return "warning"
    return "normal"


def _distribution_test(reference_counts: list[int], current_counts: list[int], psi: float) -> Dict[str, Any]:
    warning, critical = settings.DRIFT_WARNING_PSI, settings.DRIFT_CRITICAL_PSI
    ref = np.asarray(reference_counts, dtype=float)
    current = np.asarray(current_counts, dtype=float)
    ref_prop = (ref + 0.5) / (ref.sum() + ref.size * 0.5)
    expected = ref_prop * current.sum()
    try:
        p_value = float(chisquare(current, f_exp=expected).pvalue)
    except (ValueError, FloatingPointError):
        p_value = None
    return {
        "psi": round(float(psi), 6),
        "p_value": round(p_value, 8) if p_value is not None and math.isfinite(p_value) else None,
        "statistically_significant": p_value is not None and p_value < 0.01,
        "status": _level(psi, warning, critical),
        "reference_counts": reference_counts,
        "current_counts": current_counts,
    }


def _feature_vector(tx: Transaction) -> Dict[str, float]:
    result = {
        "step": float(tx.step) if tx.step is not None else math.nan,
        "amount": float(tx.amount) if tx.amount is not None else math.nan,
        "oldbalanceOrg": float(tx.oldbalanceOrg) if tx.oldbalanceOrg is not None else math.nan,
        "oldbalanceDest": float(tx.oldbalanceDest) if tx.oldbalanceDest is not None else math.nan,
    }
    result.update({f"type_{kind}": float(tx.transaction_type == kind) for kind in ("CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER")})
    return result


def _safe_json(value: str, default: Any) -> Any:
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _valid_histogram(summary: Any, boundary_key: str) -> bool:
    if not isinstance(summary, dict):
        return False
    boundaries, counts = summary.get(boundary_key), summary.get("counts")
    if not isinstance(boundaries, list) or not isinstance(counts, list) or len(counts) != len(boundaries) + 1:
        return False
    try:
        bounds = [float(value) for value in boundaries]
        values = [int(value) for value in counts]
    except (TypeError, ValueError, OverflowError):
        return False
    return (
        all(math.isfinite(value) for value in bounds)
        and bounds == sorted(bounds)
        and all(value >= 0 for value in values)
        and sum(values) > 0
    )


def _elapsed_seconds(start: Any, end: Any) -> float:
    """Subtract SQLite-naive and PostgreSQL-aware timestamps consistently as UTC."""
    normalized = []
    for value in (start, end):
        normalized.append(value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc))
    return (normalized[1] - normalized[0]).total_seconds()


class DriftMonitoringService:
    def __init__(self, baseline_path: Optional[Path] = None):
        self.baseline_path = Path(baseline_path or (settings.MODEL_DIR / "fraudshield_drift_reference.json"))
        self._baseline: Optional[Dict[str, Any]] = None
        self._baseline_checked = False

    def baseline(self) -> Optional[Dict[str, Any]]:
        if not self._baseline_checked:
            self._baseline_checked = True
            try:
                data = json.loads(self.baseline_path.read_text(encoding="utf-8"))
                prediction = data.get("prediction", {}) if isinstance(data, dict) else {}
                if (
                    isinstance(data, dict)
                    and data.get("feature_order") == FEATURE_ORDER
                    and all(_valid_histogram(data.get("features", {}).get(name), "boundaries") for name in FEATURE_ORDER)
                    and _valid_histogram(
                        {"boundaries": prediction.get("score_boundaries"), "counts": prediction.get("score_counts")},
                        "boundaries",
                    )
                    and prediction.get("sample_size", 0) > 0
                    and math.isfinite(float(prediction.get("alert_rate", math.nan)))
                    and 0 <= float(prediction["alert_rate"]) <= 1
                    and math.isclose(float(data.get("threshold", math.nan)), settings.APPROVED_THRESHOLD)
                    and data.get("reference_id")
                ):
                    self._baseline = data
            except (OSError, ValueError, TypeError, AttributeError, OverflowError):
                self._baseline = None
        return self._baseline

    def configuration(self) -> Dict[str, Any]:
        baseline = self.baseline()
        return {
            "configured": baseline is not None,
            "status": "configured" if baseline is not None else "not_configured",
            "reference_id": baseline.get("reference_id") if baseline else None,
            "reference_rows": (
                baseline.get("training_rows") or baseline.get("training_split", {}).get("row_count")
            ) if baseline else None,
            "prediction_reference_rows": baseline.get("prediction", {}).get("sample_size") if baseline else None,
            "window_size": settings.DRIFT_WINDOW_SIZE,
            "minimum_samples": settings.DRIFT_MIN_SAMPLES,
            "warning_psi": settings.DRIFT_WARNING_PSI,
            "critical_psi": settings.DRIFT_CRITICAL_PSI,
            "warning_alert_rate_delta": settings.DRIFT_WARNING_ALERT_RATE_DELTA,
            "critical_alert_rate_delta": settings.DRIFT_CRITICAL_ALERT_RATE_DELTA,
            "reference_description": baseline.get("reference_description") if baseline else None,
        }

    def _performance(self, db: Session, transaction_ids: list[int]) -> Dict[str, Any]:
        rows = db.execute(
            select(Transaction.prediction, Investigation.outcome)
            .join(Investigation, Investigation.transaction_id == Transaction.id)
            .where(Transaction.id.in_(transaction_ids), Investigation.outcome.in_([_CONFIRMED, _LEGITIMATE]))
        ).all() if transaction_ids else []
        tp = fp = fn = tn = 0
        for prediction, outcome in rows:
            flagged = prediction == PRED_SUSPICIOUS
            fraud = outcome == _CONFIRMED
            if flagged and fraud: tp += 1
            elif flagged: fp += 1
            elif fraud: fn += 1
            else: tn += 1
        labelled = tp + fp + fn + tn
        ready = labelled >= settings.DRIFT_MIN_SAMPLES and tp + fn > 0 and tn + fp > 0
        return {
            "status": "available" if ready else "insufficient_labels",
            "labelled_samples": labelled,
            "unlabelled_or_inconclusive_excluded": max(0, len(transaction_ids) - labelled),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "true_negatives": tn,
            "precision": tp / (tp + fp) if ready and tp + fp else (0.0 if ready else None),
            "recall": tp / (tp + fn) if ready else None,
            "f1_score": 2 * tp / (2 * tp + fp + fn) if ready and (2 * tp + fp + fn) else (0.0 if ready else None),
            "note": "Uses only analyst-confirmed fraud and legitimate outcomes. Unreviewed model predictions are never treated as labels.",
        }

    def _snapshot(self, db: Session, rows: list[Transaction], window_number: int) -> Dict[str, Any]:
        baseline = self.baseline()
        start, end = rows[0], rows[-1]
        transaction_ids = [row.id for row in rows]
        if baseline is None:
            status = "not_configured"
            feature_results: Dict[str, Any] = {}
            prediction_result: Dict[str, Any] = {"status": "not_configured"}
        elif len(rows) < settings.DRIFT_MIN_SAMPLES:
            status = "insufficient_data"
            feature_results = {}
            prediction_result = {"status": "insufficient_data", "sample_size": len(rows)}
        else:
            vectors = [_feature_vector(row) for row in rows]
            feature_results = {}
            for feature in FEATURE_ORDER:
                ref = baseline["features"][feature]
                counts, valid_count, missing_count = _histogram(
                    (vector[feature] for vector in vectors), ref.get("boundaries", [])
                )
                if valid_count < settings.DRIFT_MIN_SAMPLES:
                    feature_results[feature] = {"status": "insufficient_data", "sample_size": valid_count, "missing_values": missing_count, "psi": None, "p_value": None}
                    continue
                psi = population_stability_index(ref["counts"], counts)
                feature_results[feature] = {
                    **_distribution_test(ref["counts"], counts, psi),
                    "sample_size": valid_count,
                    "missing_values": missing_count,
                }
            score_ref = baseline["prediction"]
            probabilities = [float(row.fraud_score) for row in rows if row.fraud_score is not None and math.isfinite(float(row.fraud_score))]
            score_counts, valid_scores, missing_scores = _histogram(probabilities, score_ref["score_boundaries"])
            score_psi = population_stability_index(score_ref["score_counts"], score_counts) if valid_scores >= settings.DRIFT_MIN_SAMPLES else None
            alert_rate = sum(row.prediction == PRED_SUSPICIOUS for row in rows) / len(rows) if rows else None
            baseline_alert_rate = float(score_ref["alert_rate"])
            alert_delta = alert_rate - baseline_alert_rate if alert_rate is not None else None
            if alert_delta is not None and abs(alert_delta) >= settings.DRIFT_CRITICAL_ALERT_RATE_DELTA:
                alert_status = "critical"
            elif alert_delta is not None and abs(alert_delta) >= settings.DRIFT_WARNING_ALERT_RATE_DELTA:
                alert_status = "warning"
            else:
                alert_status = "normal" if alert_delta is not None else "insufficient_data"
            prediction_result = {
                "status": _level(score_psi, settings.DRIFT_WARNING_PSI, settings.DRIFT_CRITICAL_PSI) if score_psi is not None else "insufficient_data",
                "score_psi": round(score_psi, 6) if score_psi is not None else None,
                "score_test_p_value": _distribution_test(score_ref["score_counts"], score_counts, score_psi)["p_value"] if score_psi is not None else None,
                "reference_score_counts": score_ref["score_counts"],
                "current_score_counts": score_counts,
                "reference_alert_rate": baseline_alert_rate,
                "current_alert_rate": alert_rate,
                "alert_rate_delta": round(alert_delta, 6) if alert_delta is not None else None,
                "alert_rate_status": alert_status,
                "volume": len(rows),
                "volume_per_hour": round(len(rows) / max(_elapsed_seconds(start.created_at, end.created_at) / 3600, 1 / 3600), 2),
                "missing_scores": missing_scores,
                "reference_sample_size": score_ref["sample_size"],
            }
            statuses = [v.get("status") for v in feature_results.values()] + [prediction_result["status"], alert_status]
            status = (
                "critical" if "critical" in statuses
                else "warning" if "warning" in statuses
                else "insufficient_data" if "insufficient_data" in statuses
                else "normal"
            )

        performance = self._performance(db, transaction_ids)
        return {
            "window_number": window_number,
            "status": status,
            "reference_id": baseline.get("reference_id") if baseline else None,
            "sample_size": len(rows),
            "window_start_transaction_id": start.id,
            "window_end_transaction_id": end.id,
            "window_started_at": start.created_at,
            "window_ended_at": end.created_at,
            "feature_drift": feature_results,
            "prediction_drift": prediction_result,
            "performance": performance,
        }

    @staticmethod
    def _serialize(run: ModelMonitoringRun) -> Dict[str, Any]:
        return {
            "id": run.id,
            "window_number": run.window_number,
            "status": run.status,
            "reference_id": run.reference_id,
            "sample_size": run.sample_size,
            "window_start_transaction_id": run.window_start_transaction_id,
            "window_end_transaction_id": run.window_end_transaction_id,
            "window_started_at": run.window_started_at,
            "window_ended_at": run.window_ended_at,
            "created_at": run.created_at,
            "feature_drift": _safe_json(run.feature_drift_json, {}),
            "prediction_drift": _safe_json(run.prediction_drift_json, {}),
            "performance": _safe_json(run.performance_json, {}),
        }

    def run(self, db: Session, *, force: bool = True) -> Optional[Dict[str, Any]]:
        total = int(db.scalar(select(func.count(Transaction.id))) or 0)
        if total == 0:
            return {"status": "insufficient_data", "sample_size": 0, "feature_drift": {}, "prediction_drift": {"status": "insufficient_data"}, "performance": self._performance(db, [])}
        if not force and total % settings.DRIFT_WINDOW_SIZE != 0:
            return None
        previous_window = int(db.scalar(select(func.max(ModelMonitoringRun.window_number))) or 0)
        window_number = previous_window + 1
        rows = list(db.scalars(
            select(Transaction).order_by(Transaction.id.desc()).limit(settings.DRIFT_WINDOW_SIZE)
        ).all())
        rows.reverse()
        existing = db.scalar(select(ModelMonitoringRun).where(ModelMonitoringRun.window_end_transaction_id == rows[-1].id))
        if existing:
            existing.performance_json = json.dumps(self._performance(db, [row.id for row in rows]), separators=(",", ":"))
            db.commit()
            db.refresh(existing)
            return self._serialize(existing)
        result = self._snapshot(db, rows, window_number)
        run = ModelMonitoringRun(
            window_number=window_number,
            reference_id=result["reference_id"],
            window_start_transaction_id=rows[0].id,
            window_end_transaction_id=rows[-1].id,
            sample_size=len(rows),
            status=result["status"],
            feature_drift_json=json.dumps(result["feature_drift"], separators=(",", ":")),
            prediction_drift_json=json.dumps(result["prediction_drift"], separators=(",", ":")),
            performance_json=json.dumps(result["performance"], separators=(",", ":")),
            window_started_at=rows[0].created_at,
            window_ended_at=rows[-1].created_at,
        )
        try:
            db.add(run)
            db.commit()
            db.refresh(run)
        except IntegrityError:
            db.rollback()
            existing = db.scalar(select(ModelMonitoringRun).where(ModelMonitoringRun.window_end_transaction_id == rows[-1].id))
            if existing:
                return self._serialize(existing)
            raise
        return {**result, "id": run.id, "created_at": run.created_at}

    def history(self, db: Session, limit: int = 20) -> Dict[str, Any]:
        runs = db.scalars(select(ModelMonitoringRun).order_by(ModelMonitoringRun.created_at.desc(), ModelMonitoringRun.id.desc()).limit(limit)).all()
        return {"configuration": self.configuration(), "items": [self._serialize(run) for run in runs], "total_returned": len(runs)}


monitoring_service = DriftMonitoringService()


def record_completed_window() -> None:
    """Best-effort background snapshot; monitoring errors never affect a prediction."""
    db = SessionLocal()
    try:
        monitoring_service.run(db, force=False)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("Model drift snapshot failed; prediction result remains persisted")
    finally:
        db.close()
