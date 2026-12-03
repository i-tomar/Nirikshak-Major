"""Hand-built Phase 4b split and operating-point regression tests."""

import csv
import json
from pathlib import Path

import duckdb
import numpy as np
import pytest
from app.ml.realdata import bitcoinheist
from scripts.external.bitcoinheist_diagnostics import (
    _audit,
    _overlap,
    fixed_precision_threshold,
)
from scripts.external.real_eval import write_results_document


def _fixture(path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(bitcoinheist.EXPECTED)
        writer.writerows([
            ["same-train", 2015, 1, 1, 0.1, 1, 0, 1, 10, "white"],
            ["same-train", 2015, 2, 1, 0.1, 1, 0, 1, 10, "white"],
            ["cross-year", 2015, 1, 2, 0.2, 2, 0, 2, 20, "familyA"],
            ["cross-year", 2017, 1, 2, 0.2, 2, 0, 2, 20, "familyA"],
            ["validation", 2016, 1, 3, 0.3, 3, 0, 3, 30, "white"],
            ["test", 2017, 1, 4, 0.4, 4, 0, 4, 40, "familyB"],
        ])


def test_strict_split_has_zero_address_overlap(tmp_path: Path):
    source = tmp_path / "heist.csv"
    _fixture(source)
    with duckdb.connect(":memory:") as db:
        db.read_csv(str(source)).create_view("records")
        db.execute("CREATE TEMP TABLE first_year AS SELECT address,MIN(year) first_year FROM records GROUP BY address")
        assert _overlap(db, "strict")["addresses_across_slices"] == 0
        assert _overlap(db, "year")["addresses_across_slices"] == 1


def test_random_overlap_counts_only_cross_slice_addresses(tmp_path: Path):
    source = tmp_path / "heist.csv"
    _fixture(source)
    with duckdb.connect(":memory:") as db:
        db.read_csv(str(source)).create_view("records")
        db.execute("CREATE TEMP TABLE assigned AS SELECT *,CASE WHEN address='same-train' AND day=1 THEN 0 WHEN address='same-train' THEN 4 WHEN address='cross-year' AND year=2015 THEN 0 WHEN address='cross-year' THEN 2 ELSE 3 END bucket FROM records")
        assert _overlap(db, "random")["addresses_across_slices"] == 1


def test_label_mapping_and_feature_exclusion_are_audited(tmp_path: Path):
    source = tmp_path / "heist.csv"
    _fixture(source)
    with duckdb.connect(":memory:") as db:
        db.read_csv(str(source)).create_view("records")
        audit = _audit(db)
    assert audit["source_rows"] == 6
    assert audit["raw_label_mapping"] == {"familyA": "ransomware", "familyB": "ransomware", "white": "white"}
    assert audit["duplicate_extra_rows"] == 2
    assert audit["exact_duplicate_extra_rows"] == 0
    assert set(audit["excluded_from_features"]) == {"address", "year", "day", "label"}
    assert not audit["label_derived_feature"]
    assert {item["feature"] for item in audit["features"]} == set(bitcoinheist.FEATURES)


def test_fixed_precision_threshold_uses_validation_labels_only():
    truth = np.array([1, 0, 1, 0], dtype=np.int8)
    scores = np.array([0.9, 0.8, 0.7, 0.1])
    assert fixed_precision_threshold(truth, scores, 0.6) == pytest.approx(0.7)
    assert fixed_precision_threshold(truth, scores, 1.0) == pytest.approx(0.9)
    with pytest.raises(ValueError):
        fixed_precision_threshold(truth, scores, 0.0)


def test_stale_diagnostic_schema_cannot_break_real_eval_document(tmp_path: Path):
    """A prior diagnostic JSON must be ignored until the new runner replaces it."""
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"data_sha256": {"source": "hash"},
                               "strict_model_file_sha256": "model"}), encoding="utf-8")
    heist = {"status": "evaluated", "data_sha256": {"source": "hash"},
             "model_file_sha256": "model",
             "comparison": {name: {"pr_auc": 0.1, "recall": 0.2}
                            for name in ("xgboost", "logistic_regression", "trivial_prevalence")},
             "per_family": [], "per_year": []}
    output = tmp_path / "results.md"
    write_results_document(output, {"elliptic": {"status": "not_available"},
                                    "bitcoinheist": heist}, old)
    assert "BitcoinHeist diagnostics" not in output.read_text(encoding="utf-8")
