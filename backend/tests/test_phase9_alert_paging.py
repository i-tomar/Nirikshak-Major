"""Phase 9 regression tests for filtered, stable alert pagination."""

import json
from pathlib import Path

import polars as pl
import pytest
from app.main import app
from app.routers import alerts, datasets
from fastapi.testclient import TestClient


@pytest.fixture
def alert_leads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    leads_path = tmp_path / "leads.parquet"
    pl.DataFrame(
        {
            "alert_id": ["ALT-0001", "ALT-0002", "ALT-0003"],
            "rank": [1, 2, 3],
            "wallet_address": ["walletA0001", "walletB0002", "walletC0003"],
            "risk_score": [90.0, 70.0, 30.0],
            "confidence": [0.8, 0.6, 0.4],
            "risk_level": ["CRITICAL", "HIGH", "LOW"],
            "anomaly_score": [0.9, 0.7, 0.3],
            "anomaly_percentile": [99.0, 90.0, 20.0],
            "transaction_count": [8, 4, 1],
            "total_input_amount": [3.0, 2.0, 1.0],
            "total_output_amount": [2.9, 1.9, 0.9],
            "unique_ip_count": [2, 1, 0],
            "unique_country_count": [1, 1, 0],
            "reasons_json": [
                json.dumps([{"explanation": "Measured lead one"}]),
                json.dumps([{"explanation": "Measured lead two"}]),
                json.dumps([{"explanation": "Measured lead three"}]),
            ],
            "pattern_name": ["peeling", "coinjoin", None],
            "data_source": ["synthetic", "synthetic", "synthetic"],
        }
    ).write_parquet(leads_path)
    monkeypatch.setattr(alerts, "has_analysis_data", lambda: True)
    monkeypatch.setattr(alerts, "get_analysis_paths", lambda: {"leads": leads_path})


def test_alert_page_uses_rank_order_and_reports_page_metadata(alert_leads: None) -> None:
    with TestClient(app) as client:
        response = client.get("/api/alerts", params={"limit": 1, "offset": 1})

    assert response.status_code == 200
    body = response.json()
    assert body["total_leads"] == 3
    assert body["filtered_count"] == 3
    assert body["returned_count"] == 1
    assert body["limit"] == 1
    assert body["offset"] == 1
    assert body["data_source"] == "synthetic"
    assert body["leads"][0]["rank"] == 2
    assert body["leads"][0]["wallet_address"] == "walletB0002"
    assert body["leads"][0]["confidence"] == 0.6
    assert body["leads"][0]["data_source"] == "synthetic"


def test_alert_filters_apply_before_pagination(alert_leads: None) -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/alerts",
            params={
                "risk_level": "HIGH",
                "min_risk_score": 60,
                "pattern": "coinjoin",
                "limit": 1,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["filtered_count"] == 1
    assert body["returned_count"] == 1
    assert body["leads"][0]["pattern_name"] == "coinjoin"


def test_alert_pattern_filter_rejects_unknown_values(alert_leads: None) -> None:
    with TestClient(app) as client:
        response = client.get("/api/alerts", params={"pattern": "made-up"})

    assert response.status_code == 422


def test_analysis_source_comes_from_active_dataset_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_path = tmp_path / "active_dataset.json"
    manifest_path.write_text(json.dumps({"data_source": "unlabelled_upload"}), encoding="utf-8")
    monkeypatch.setattr(datasets, "MANIFEST_FILE", manifest_path)

    assert datasets.active_dataset_data_source() == "unlabelled_upload"
