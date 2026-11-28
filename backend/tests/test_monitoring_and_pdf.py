import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models import Base, Investigation, ModelMonitoringRun, Transaction
from app.services.monitoring_service import (
    DriftMonitoringService,
    _histogram,
    population_stability_index,
)
from app.services.report_service import transactions_pdf

API = "/api/v1"


def _reference():
    features = {
        name: {"boundaries": [0.5], "counts": [2, 2]}
        for name in (
            "step", "amount", "oldbalanceOrg", "oldbalanceDest",
            "type_CASH_IN", "type_CASH_OUT", "type_DEBIT", "type_PAYMENT", "type_TRANSFER",
        )
    }
    return {
        "reference_id": "test-reference",
        "training_rows": 4,
        "reference_description": "Test-only reference fixture.",
        "threshold": 0.468,
        "feature_order": list(features),
        "features": features,
        "prediction": {
            "score_boundaries": [0.5], "score_counts": [2, 2],
            "sample_size": 4, "alert_rate": 0.5,
        },
    }


def _transaction(index, *, flagged=False):
    return Transaction(
        transaction_reference=f"MON-{index}", step=index, amount=float(index * 10),
        oldbalanceOrg=float(index * 20), oldbalanceDest=float(index * 5),
        transaction_type="CASH_OUT" if index % 2 else "PAYMENT",
        fraud_score=0.8 if flagged else 0.2,
        prediction="Suspicious" if flagged else "Not Flagged",
        risk_level="High" if flagged else "Low", threshold=0.468,
        investigation_status="resolved", created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


def test_psi_and_histograms_handle_empty_bins_and_missing_values():
    assert population_stability_index([10, 0], [10, 0]) == pytest.approx(0)
    assert population_stability_index([10, 0], [0, 10]) > 1
    counts, valid, missing = _histogram([0.1, 0.9, float("nan"), float("inf")], [0.5])
    assert counts == [1, 1]
    assert (valid, missing) == (2, 2)
    with pytest.raises(ValueError):
        population_stability_index([0, 0], [1, 0])
    incomplete = SimpleNamespace(step=None, amount=5, oldbalanceOrg=0, oldbalanceDest=0, transaction_type="PAYMENT")
    from app.services.monitoring_service import _feature_vector
    assert _feature_vector(incomplete)["step"] != _feature_vector(incomplete)["step"]  # NaN is retained as missing.


def test_monitoring_persists_drift_idempotently_and_only_scores_confirmed_labels(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DRIFT_WINDOW_SIZE", 4)
    monkeypatch.setattr(settings, "DRIFT_MIN_SAMPLES", 2)
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps(_reference()), encoding="utf-8")

    engine = create_engine(f"sqlite:///{tmp_path / 'monitoring.db'}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = session_factory()
    try:
        transactions = [_transaction(i, flagged=i > 2) for i in range(1, 5)]
        db.add_all(transactions)
        db.flush()
        db.add_all([
            Investigation(investigation_reference=f"CASE-{i}", transaction_id=tx.id,
                          status="resolved", outcome="Confirmed Fraud" if i == 4 else "Legitimate Transaction")
            for i, tx in enumerate(transactions, start=1)
        ])
        db.commit()

        service = DriftMonitoringService(reference)
        result = service.run(db, force=True)
        assert result["reference_id"] == "test-reference"
        assert result["sample_size"] == 4
        assert result["window_start_transaction_id"] == transactions[0].id
        assert result["window_end_transaction_id"] == transactions[-1].id
        assert set(result["feature_drift"]) == set(_reference()["feature_order"])
        assert result["prediction_drift"]["score_psi"] is not None
        assert result["prediction_drift"]["alert_rate_delta"] is not None
        assert result["performance"]["labelled_samples"] == 4
        assert result["performance"]["true_positives"] == 1
        assert result["performance"]["false_positives"] == 1
        assert result["performance"]["false_negatives"] == 0
        assert "Unreviewed model predictions are never treated as labels" in result["performance"]["note"]

        repeated = service.run(db, force=True)
        assert repeated["id"] == result["id"]
        assert db.query(ModelMonitoringRun).count() == 1
        assert service.history(db)["total_returned"] == 1
        db.add(_transaction(5))
        db.commit()
        next_result = service.run(db, force=True)
        assert next_result["window_number"] == 2
        assert service.history(db)["total_returned"] == 2
    finally:
        db.close()
        engine.dispose()


def test_monitoring_marks_small_windows_insufficient(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DRIFT_WINDOW_SIZE", 4)
    monkeypatch.setattr(settings, "DRIFT_MIN_SAMPLES", 3)
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps(_reference()), encoding="utf-8")
    engine = create_engine(f"sqlite:///{tmp_path / 'small.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        db.add(_transaction(1))
        db.commit()
        result = DriftMonitoringService(reference).run(db)
        assert result["status"] == "insufficient_data"
        assert result["feature_drift"] == {}
        assert result["prediction_drift"]["status"] == "insufficient_data"
    finally:
        db.close()
        engine.dispose()


def test_pdf_contains_report_content_not_only_a_pdf_header(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'pdf.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        db.add(_transaction(1))
        db.commit()
        pdf = transactions_pdf(db, None, None)
        assert pdf.startswith(b"%PDF-")
        assert b"FRAUDSHIELD" in pdf
        assert b"TRANSACTION RISK REPORT" in pdf
        assert b"MON-1" in pdf
        assert b"Period trend totals" in pdf
        assert pdf.rstrip().endswith(b"%%EOF")
    finally:
        db.close()
        engine.dispose()


def test_monitoring_api_requires_auth_and_returns_configuration(client, bi_headers):
    assert client.get(f"{API}/model/monitoring").status_code == 401
    assert client.get(f"{API}/model/monitoring?limit=101", headers=bi_headers).status_code == 422
    response = client.get(f"{API}/model/monitoring", headers=bi_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["configuration"]["configured"] is True
    assert body["configuration"]["reference_rows"] > 1_000_000
    assert isinstance(body["items"], list)
    assert client.post(f"{API}/model/monitoring/run").status_code == 401
    run = client.post(f"{API}/model/monitoring/run", headers=bi_headers)
    assert run.status_code == 200
    assert run.json()["status"] in {"normal", "warning", "critical", "insufficient_data", "not_configured"}


def test_pdf_export_requires_auth_and_returns_a_pdf(client, bi_headers):
    assert client.get(f"{API}/reports/export?format=pdf").status_code == 401
    invalid_range = client.get(f"{API}/reports/export?format=pdf&date_from=2026-02-01&date_to=2026-01-01", headers=bi_headers)
    assert invalid_range.status_code == 400
    response = client.get(f"{API}/reports/export?format=pdf", headers=bi_headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content.startswith(b"%PDF-")
    assert response.content.rstrip().endswith(b"%%EOF")
