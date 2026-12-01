"""Small audited-format fixtures for isolated real public data benchmarks."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from app.main import app
from app.ml.realdata import bitcoinheist, elliptic
from app.ml.realdata.common import load_verified, train_models
from app.routers import models
from fastapi.testclient import TestClient
from scripts.external.real_eval import run


def _elliptic_files(root: Path) -> Path:
    directory = root / "elliptic"
    directory.mkdir()
    with (directory / "elliptic_txs_features.csv").open(
        "w", newline="", encoding="utf-8"
    ) as features, (directory / "elliptic_txs_classes.csv").open(
        "w", newline="", encoding="utf-8"
    ) as classes:
        feature_writer = csv.writer(features)
        class_writer = csv.writer(classes)
        class_writer.writerow(["txId", "class"])
        for step in (1, 2, 3):
            for index in range(50):
                txid = step * 1_000 + index
                label = "unknown" if index == 49 else "1" if index % 5 == 0 else "2"
                signal = 5.0 if label == "1" else 0.0
                feature_writer.writerow(
                    [txid, step, signal + index / 100]
                    + [float((index + field) % 7) / 10 for field in range(164)]
                )
                class_writer.writerow([txid, label])
    return directory


def _heist_file(root: Path) -> Path:
    directory = root / "bitcoinheist"
    directory.mkdir()
    source = directory / "BitcoinHeistData.csv"
    with source.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(bitcoinheist.EXPECTED)
        for year in (2011, 2012, 2013):
            for index in range(80):
                positive = index % 5 == 0
                writer.writerow(
                    [
                        f"address-{year}-{index}",
                        year,
                        index + 1,
                        10 if positive else 1,
                        0.5 if positive else 0.05,
                        4 if positive else 1,
                        1 if positive else 0,
                        8 if positive else 2,
                        1000 if positive else 100,
                        "familyA" if positive else "white",
                    ]
                )
        for year in (2012, 2013):
            writer.writerow(["address-2011-0", year, 1, 10, 0.5, 4, 1, 8, 1000, "familyA"])
    return source


def test_elliptic_time_unknown_and_hash_guard(tmp_path: Path):
    directory = _elliptic_files(tmp_path)
    model_dir = tmp_path / "models"
    result = elliptic.evaluate(
        directory, model_dir, fit_through=1, validation_through=2, estimators=20
    )
    assert [result["splits"][name]["first_step"] for name in ("train", "validation", "test")] == [1, 2, 3]
    assert all(result["splits"][name]["rows"] == 49 for name in result["splits"])
    assert result["comparison"]["xgboost"]["pr_auc"] > result["comparison"]["trivial_prevalence"]["pr_auc"]
    assert len(result["per_step"]) == 1 and result["per_step"][0]["step"] == 3
    assert load_verified(model_dir)["threshold"] == result["comparison"]["validation_threshold"]
    again = elliptic.evaluate(
        directory, model_dir, fit_through=1, validation_through=2, estimators=20
    )
    assert again["model_file_sha256"] == result["model_file_sha256"]
    with (model_dir / "model.joblib").open("ab") as artifact:
        artifact.write(b"tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_verified(model_dir)


def test_bitcoinheist_year_address_guard_family_and_shap(tmp_path: Path):
    source = _heist_file(tmp_path)
    result = bitcoinheist.evaluate(
        source,
        tmp_path / "models",
        fit_through=2011,
        validation_year=2012,
        estimators=20,
        shap_rows=16,
    )
    assert result["excluded_cross_slice_rows"] == 2
    assert [result["splits"][name]["first_year"] for name in ("train", "validation", "test")] == [2011, 2012, 2013]
    assert all(result["splits"][name]["rows"] == 80 for name in result["splits"])
    assert result["per_family"][0]["family"] == "familyA"
    assert result["per_family"][0]["rows"] == 16
    assert result["shap_sample_rows"] == 16
    assert {item["feature"] for item in result["shap_top_features"]} == set(bitcoinheist.FEATURES)
    again = bitcoinheist.evaluate(
        source,
        tmp_path / "models",
        fit_through=2011,
        validation_year=2012,
        estimators=20,
        shap_rows=16,
    )
    assert again["model_file_sha256"] == result["model_file_sha256"]


def test_label_shuffle_near_chance_and_baselines_reported():
    rng = np.random.default_rng(42)
    arrays = []
    labels = []
    for _ in range(3):
        y = (rng.random(600) < 0.2).astype(np.int8)
        x = rng.normal(size=(600, 3))
        x[:, 0] += 4 * y
        arrays.append(x)
        labels.append(y)
    _, result = train_models(*[item for pair in zip(arrays, labels, strict=True) for item in pair], estimators=40)
    assert result["xgboost"]["pr_auc"] > result["trivial_prevalence"]["pr_auc"]
    assert abs(result["label_shuffle"]["pr_auc"] - result["test_prevalence"]) < 0.1
    assert result["logistic_regression"]["rows"] == result["xgboost"]["rows"]
    _, changed_test = train_models(
        arrays[0],
        labels[0],
        arrays[1],
        labels[1],
        arrays[2],
        1 - labels[2],
        estimators=40,
    )
    assert changed_test["validation_threshold"] == result["validation_threshold"]
    assert changed_test["xgboost"]["pr_auc"] != result["xgboost"]["pr_auc"]


def test_real_data_api_missing_bounded_and_no_raw_label(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(models, "DATA_DIR", tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/model/real-data").json() == {"status": "not_evaluated"}
        analysis = tmp_path / "analysis"
        analysis.mkdir()
        report = analysis / "real_eval_elliptic.json"
        report.write_text(json.dumps({"status":"evaluated","data_source":"real_public","dataset":"elliptic","label":"secret-label","comparison":{}}),encoding="utf-8")
        response = client.get("/api/model/real-data")
        assert response.status_code == 200
        assert response.json()["status"] == "partial"
        assert "secret-label" not in response.text
        report.write_text(" " * 512_001, encoding="utf-8")
        with pytest.raises(ValueError, match="response bound"):
            models.get_real_data_results()


def test_real_eval_missing_files_reports_not_available(tmp_path: Path):
    results = run(
        tmp_path / "absent", tmp_path / "reports", tmp_path / "models", None
    )
    assert {name: item["status"] for name, item in results.items()} == {
        "elliptic": "not_available",
        "bitcoinheist": "not_available",
    }
    assert (tmp_path / "reports" / "real_eval_elliptic.json").is_file()
    assert (tmp_path / "reports" / "real_eval_bitcoinheist.json").is_file()
