"""Hand-built Phase 5 explanation, ledger, snapshot and API checks."""

import json
import re
from hashlib import sha256
from pathlib import Path

import joblib  # type: ignore[import-untyped]
import numpy as np
import polars as pl
import pytest
from app.main import app
from app.ml.detail import compare_snapshots, generate_details
from app.ml.evidence import blind_spots, build_ledger
from app.ml.explain import explain_top_k
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.sufficiency import compute_sufficiency
from app.ml.supervised import FEATURES, MODEL_VERSION, file_sha256
from app.routers import alerts, models
from fastapi.testclient import TestClient
from xgboost import XGBClassifier


def _model_fixture(tmp_path: Path) -> tuple[pl.DataFrame, pl.DataFrame, Path, Path]:
    rng = np.random.default_rng(42)
    matrix = rng.normal(size=(40, len(FEATURES)))
    target = (matrix[:, 0] + matrix[:, 1] > 0).astype(int)
    model = XGBClassifier(n_estimators=12, max_depth=2, n_jobs=1,
                          random_state=42, eval_metric="logloss")
    model.fit(matrix, target)
    features = pl.DataFrame({"wallet_address": [f"w{i:03}" for i in range(40)],
                             **{name: matrix[:, index] for index, name in enumerate(FEATURES)}})
    leads = pl.DataFrame({"wallet_address": features["wallet_address"],
                          "priority_score": np.arange(40, dtype=float)})
    directory = tmp_path / "model"
    directory.mkdir()
    artifact = directory / "supervised_model.joblib"
    joblib.dump({"model": model}, artifact)
    source = tmp_path / "transactions.parquet"
    source.write_bytes(b"fixture input")
    (directory / "model_card.json").write_text(json.dumps({
        "model_version": MODEL_VERSION, "features": FEATURES,
        "data_sha256": file_sha256(source),
        "model_file_sha256": file_sha256(artifact),
    }), encoding="utf-8")
    return leads, features, directory, source


def test_shap_additivity_determinism_and_tamper_guard(tmp_path: Path):
    leads, features, directory, source = _model_fixture(tmp_path)
    first, importance = explain_top_k(leads, features, directory, source,
                                      top_k=3, background_rows=8)
    second, again = explain_top_k(leads, features, directory, source,
                                  top_k=3, background_rows=8)
    assert {name: item.model_dump_json() for name, item in first.items()} == {
        name: item.model_dump_json() for name, item in second.items()
    }
    assert importance == again and len(importance) == len(FEATURES)
    assert len(first) == 3
    for explanation in first.values():
        assert explanation.status == "explained"
        assert explanation.method == "Tree SHAP raw margin"
        assert len(explanation.top_contributions) == 8
        assert explanation.base_value is not None
        assert explanation.all_shap_sum is not None
        assert explanation.model_output is not None
        assert explanation.base_value + explanation.all_shap_sum == pytest.approx(
            explanation.model_output, abs=1e-4
        )
        assert explanation.deviation_label == "deviation explanation"
    with (directory / "supervised_model.joblib").open("ab") as stream:
        stream.write(b"tamper")
    with pytest.raises(ValueError, match="hash mismatch"):
        explain_top_k(leads, features, directory, source, top_k=3, background_rows=8)


def _ledger():
    row = {"transaction_count": 2, "total_input_amount": 3.0,
           "activity_duration_seconds": 400.0, "amount_fragmentation_score": 0.5,
           "entity_cluster_id": "cluster-A", "contributing_path": ["w1", "w2"],
           "min_hops_to_seed": 1}
    patterns = [{"pattern_id": "p1", "pattern_type": "coinjoin",
                 "member_txids": ["tx-1"], "member_addresses": ["w1"],
                 "confidence": 0.7}]
    correlations = [{"rule_name": "txid_join", "is_direct": True,
                     "txid": "tx-1", "target_id": "1.2.3.4", "confidence": 0.95,
                     "rule_version": "1", "caveat": ""},
                    {"rule_name": "shared_ip", "is_direct": False,
                     "txid": "tx-2", "target_id": "1.2.3.4", "confidence": 0.3,
                     "rule_version": "1", "caveat": "COMMON_INFRASTRUCTURE"}]
    return build_ledger(row, ["tx-1", "tx-2"], patterns, correlations,
                        {"transaction_count": 1.0})


def test_ledger_source_types_groups_wording_and_blind_spots():
    ledger = _ledger()
    groups = (ledger.behavioural, ledger.structural, ledger.network_contextual)
    assert all(item.group == name for name, group in zip(
        ("Behavioural", "Structural", "Network/Contextual"), groups, strict=True
    ) for item in group)
    assert all(set(item.source_txids) <= {"tx-1", "tx-2"} for group in groups for item in group)
    assert all(item.evidence_type == "direct" for item in ledger.behavioural)
    assert all(item.evidence_type == "inferred" for item in ledger.structural)
    assert [item.evidence_type for item in ledger.network_contextual] == ["contextual", "direct"] or [item.evidence_type for item in ledger.network_contextual] == ["direct", "contextual"]
    assert all(item.evidence_type != "direct" for item in ledger.network_contextual
               if "txid_join" not in item.reference)
    forbidden = re.compile(r"\b(?:owned by|owns|belongs to|criminal|guilty|proof|court)\b", re.IGNORECASE)
    assert all(not forbidden.search(item.statement) for group in groups for item in group)
    assert all(not forbidden.search(item.reference) for group in groups for item in group)
    low = compute_sufficiency(1, 0, 1, 1, ledger.group_count())
    codes = {item.code for item in blind_spots(ledger, low, "real_plus_simulated_network")}
    assert codes == {"POSSIBLE_VPN_TOR_OR_SHARED_IP", "COINJOIN_AMBIGUITY",
                     "SPARSE_HISTORY", "NO_EXTERNAL_LABELS", "NO_KYC_ATTRIBUTION",
                     "SIMULATED_NETWORK_LAYER"}
    high = compute_sufficiency(30, 60, 1, 8, 3)
    empty = build_ledger({}, [], [], [], {})
    assert {item.code for item in blind_spots(empty, high, "synthetic")} == {
        "NO_EXTERNAL_LABELS", "NO_KYC_ATTRIBUTION"
    }
    text = json.dumps({"ledger": ledger.model_dump(), "blind_spots": [
        item.model_dump() for item in blind_spots(ledger, low, "synthetic")
    ]}).lower()
    assert "ground_truth" not in text and "scenario" not in text


def test_two_run_snapshot_and_sparse_end_to_end(tmp_path: Path):
    feature_values = {name: [1.0, 4.0] for name in set(NUMERICAL_FEATURE_NAMES + FEATURES)}
    feature_values["transaction_count"] = [1.0, 4.0]
    features = pl.DataFrame({"wallet_address": ["w1", "w2"], **feature_values})
    base = {"wallet_address": "w1", "priority_score": 10.0, "priority_tier": "LOW",
            "transaction_count": 1, "activity_duration_seconds": 0.0,
            "network_observation_count": 0, "entity_cluster_id": "c1",
            "contributing_path": None, "dataset_sha256": "a" * 64,
            "model_version": MODEL_VERSION, "correlation_rule_version": "2b-1",
            "run_id": "run-1", "data_source": "synthetic",
            "total_input_amount": 1.0, "amount_fragmentation_score": 0.0}
    data = tmp_path / "data"
    data.mkdir()
    paths = {name: data / f"{name}.parquet" for name in (
        "transactions", "tx_inputs", "tx_outputs", "correlations"
    )}
    paths["transactions"].write_bytes(b"fixture")
    pl.DataFrame({"wallet_address": ["w1"], "txid": ["tx-1"]}).write_parquet(paths["tx_inputs"])
    pl.DataFrame({"wallet_address": ["w1"], "txid": ["tx-1"]}).write_parquet(paths["tx_outputs"])
    first, _, snapshot1 = generate_details(pl.DataFrame([base]), features, [], paths,
                                          None, top_k=1, run_at="fixed-time")
    again, _, _ = generate_details(pl.DataFrame([base]), features, [], paths,
                                   None, top_k=1, run_at="fixed-time")
    assert sha256(first["payload_json"][0].encode()).hexdigest() == sha256(
        again["payload_json"][0].encode()
    ).hexdigest()
    payload = json.loads(first["payload_json"][0])
    assert payload["sufficiency"]["label"] == "LOW"
    assert "SPARSE_HISTORY" in {item["code"] for item in payload["blind_spots"]}
    assert "ground_truth" not in first["payload_json"][0]
    assert "scenario" not in first["payload_json"][0].lower()
    explanation_text = json.dumps({key: value for key, value in payload.items()
                                   if key != "how_to_read_this"})
    assert not re.search(r"\b(?:owned by|owns|belongs to|criminal|guilty|proof|court)\b",
                         explanation_text, re.IGNORECASE)
    changed = {**base, "priority_score": 80.0, "priority_tier": "HIGH",
               "run_id": "run-2", "transaction_count": 2}
    _, _, snapshot2 = generate_details(pl.DataFrame([changed]), features, [], paths,
                                      None, top_k=1, run_at="fixed-time")
    comparison = compare_snapshots(snapshot1, snapshot2)["changes"]["w1"]
    assert comparison["status"] == "changed"
    assert comparison["previous_priority"] == 10.0
    assert comparison["current_priority"] == 80.0
    assert comparison["feature_movements"]
    assert "Largest feature movement:" in comparison["explanation"]
    assert "Evidence appeared:" in comparison["explanation"]
    assert compare_snapshots(None, snapshot1)["previous_run_id"] is None


def test_alert_api_bounds_injection_and_no_previous_run(tmp_path: Path, monkeypatch):
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    row = {"alert_id": "ALT-1", "wallet_address": "w1", "rank": 1,
           "risk_score": 51.0, "risk_level": "MEDIUM", "anomaly_score": 0.2,
           "anomaly_percentile": 60.0, "sub_anomaly_score": 1.0,
           "sub_activity_score": 1.0, "sub_network_score": 1.0,
           "sub_behavior_score": 1.0, "transaction_count": 1,
           "input_transaction_count": 1, "output_transaction_count": 0,
           "total_input_amount": 1.0, "total_output_amount": 0.0,
           "wallet_degree": 0, "unique_counterparty_count": 0,
           "burstiness": 0.0, "amount_fragmentation_score": 0.0,
           "first_seen": "2025-01-01", "last_seen": "2025-01-01",
           "unique_ip_count": 0, "unique_country_count": 0,
           "unique_asn_count": 0, "reasons_json": "[]"}
    lead_path = analysis / "investigative_leads.parquet"
    pl.DataFrame([row]).write_parquet(lead_path)
    monkeypatch.setattr(alerts, "has_analysis_data", lambda: True)
    monkeypatch.setattr(alerts, "get_analysis_paths", lambda: {
        "leads": lead_path, "features": analysis / "absent.parquet"
    })
    with TestClient(app) as client:
        response = client.get("/api/alerts/ALT-1")
        assert response.status_code == 200
        assert response.json()["alert_id"] == "ALT-1"
        assert "ground_truth" not in response.text and "scenario" not in response.text
        assert client.get("/api/alerts/ALT-1/changes").json()["status"] == "no_previous_run"
        (analysis / "alert_changes.json").write_text(json.dumps({
            "changes": {"w1": {"status": "changed", "previous_run_id": "r1",
                               "current_run_id": "r2", "previous_priority": 10.0,
                               "current_priority": 51.0,
                               "feature_movements": [{"feature": "transaction_count",
                                                      "previous": 1.0, "current": 2.0,
                                                      "delta": 1.0}]}}
        }), encoding="utf-8")
        changed_response = client.get("/api/alerts/ALT-1/changes")
        assert changed_response.status_code == 200
        assert changed_response.json()["feature_movements"][0]["delta"] == 1.0
        for payload in ("' OR 1=1 --", "x;DROP TABLE leads", "../secret", "x" * 129):
            for suffix in ("", "/changes"):
                result = client.get("/api/alerts/" + payload + suffix)
                assert result.status_code in {404, 422}
                assert "secret" not in result.text
    assert lead_path.is_file()


def test_model_feature_router_has_no_fixed_importances():
    source = Path(models.__file__).read_text(encoding="utf-8")
    assert '"feature_importances": [' not in source
    assert "feature_importance.json" in source
