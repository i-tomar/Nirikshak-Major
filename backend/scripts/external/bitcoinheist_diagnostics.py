"""Reproducible, offline BitcoinHeist split and calibration diagnostics."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from sklearn.metrics import (  # type: ignore[import-untyped]
    average_precision_score,
    precision_recall_curve,
)
from xgboost import XGBClassifier

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))

from app.ml.realdata import bitcoinheist
from app.ml.realdata.common import SEED, file_sha256, load_verified, metric_values
from scripts.benchmark_ingest import peak_ram_mib

PRECISION_TARGET = 0.05
K = 100
MIN_FAMILY_POSITIVES = 30
FEATURES = bitcoinheist.FEATURES
SELECT = "SELECT year,day,label,length,weight,count,looped,neighbors,income FROM "


def _arrays(db: duckdb.DuckDBPyConnection, table: str, clause: str, values: list[int]) -> dict[str, np.ndarray]:
    """Read only model columns in bounded batches with fixed lexical ordering."""
    if table not in {"records", "assigned", "family_records"} or clause not in {
        "bucket = ?", "bucket = ? OR bucket = ?", "year <= ?", "year = ?", "year > ?",
        "year = ? AND day <= ?", "year = ? AND day > ?", "year = ? AND day > ? AND day <= ?",
    }:
        raise ValueError("Unsupported diagnostic slice")
    db.execute(SELECT + table + " WHERE " + clause + " ORDER BY year,day,label,length,weight,count,looped,neighbors,income", values)
    vectors: list[np.ndarray] = []
    families: list[np.ndarray] = []
    years: list[np.ndarray] = []
    while True:
        chunk = db.fetch_df_chunk(vectors_per_chunk=48)
        if chunk.empty:
            break
        vectors.append(chunk[FEATURES].to_numpy(dtype=np.float64))
        families.append(chunk["label"].to_numpy(dtype=str))
        years.append(chunk["year"].to_numpy(dtype=np.int16))
    if not vectors:
        raise ValueError("Empty diagnostic slice")
    family = np.concatenate(families)
    return {"matrix": np.concatenate(vectors), "family": family,
            "target": (family != "white").astype(np.int8), "year": np.concatenate(years)}


def fixed_precision_threshold(truth: np.ndarray, scores: np.ndarray, target: float = PRECISION_TARGET) -> float | None:
    """Maximize validation recall while meeting a predeclared precision target."""
    if not 0 < target <= 1 or len(np.unique(truth)) < 2:
        raise ValueError("Invalid fixed-precision validation input")
    precision, recall, thresholds = precision_recall_curve(truth, scores)
    eligible = np.flatnonzero(precision[:-1] >= target)
    if len(eligible) == 0:
        return None
    best = eligible[np.argmax(recall[eligible])]
    return float(thresholds[best])


def _summary(part: dict[str, np.ndarray]) -> dict[str, int]:
    positive = int(part["target"].sum())
    return {"rows": len(part["target"]), "positive": positive,
            "negative": len(part["target"]) - positive}


def _metrics(y: np.ndarray, scores: np.ndarray, threshold: float | None,
             train_rate: float) -> dict[str, Any]:
    result: dict[str, Any] = metric_values(y, scores, threshold if threshold is not None else float("inf"), K)
    result["trivial_baseline"] = metric_values(y, np.full(len(y), train_rate), 1.0, K)
    result["recall_at_fixed_precision"] = result["recall"]
    result["fixed_precision_target"] = PRECISION_TARGET
    result["threshold_from_validation"] = threshold
    result["predicted_positive"] = int(np.count_nonzero(scores >= threshold)) if threshold is not None else 0
    return result


def _fit(parts: dict[str, dict[str, np.ndarray]], *, family: str | None = None,
         parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    labels = {name: (part["family"] == family).astype(np.int8) if family else part["target"]
              for name, part in parts.items()}
    if len(np.unique(labels["train"])) < 2 or len(np.unique(labels["validation"])) < 2:
        raise ValueError("Train and validation require both classes")
    weight = float((labels["train"] == 0).sum() / (labels["train"] == 1).sum())
    options: dict[str, Any] = {"n_estimators": 120, "max_depth": 4, "learning_rate": 0.05,
                               "tree_method": "hist", "n_jobs": 4, "random_state": SEED,
                               "scale_pos_weight": weight, "eval_metric": "logloss"}
    if parameters:
        options.update(parameters)
    model = XGBClassifier(**options)
    model.fit(parts["train"]["matrix"], labels["train"])
    raw_val = model.predict_proba(parts["validation"]["matrix"])[:, 1]
    calibration = IsotonicRegression(out_of_bounds="clip")
    calibration.fit(raw_val, labels["validation"])
    val = calibration.predict(raw_val)
    threshold = fixed_precision_threshold(labels["validation"], val)
    test = calibration.predict(model.predict_proba(parts["test"]["matrix"])[:, 1])
    return {"splits": {name: {**_summary({"target": y}),
                              "positive_rate": float(y.mean())} for name, y in labels.items()},
            "validation_pr_auc": float(average_precision_score(labels["validation"], val)),
            "validation_precision_at_threshold": metric_values(labels["validation"], val,
                threshold if threshold is not None else float("inf"), K)["precision"],
            "metrics": _metrics(labels["test"], test, threshold, float(labels["train"].mean())),
            "parameters": {key: options[key] for key in ("n_estimators", "max_depth", "learning_rate")}}


def _one(db: duckdb.DuckDBPyConnection, query: str) -> tuple[Any, ...]:
    """Require one aggregate row from a fixed diagnostic query."""
    row = db.execute(query).fetchone()
    if row is None:
        raise ValueError("Diagnostic aggregate returned no row")
    return row


def _audit(db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    raw = db.execute("SELECT year,label,COUNT(*) FROM records GROUP BY year,label ORDER BY year,label").fetchall()
    by_year = [{"year": int(year), "raw_label": label, "class": "white" if label == "white" else "ransomware",
                "rows": int(count)} for year, label, count in raw]
    rows = sum(item["rows"] for item in by_year)
    duplicates = _one(db, "SELECT COUNT(*),SUM(n-1),MAX(n) FROM (SELECT COUNT(*) n FROM records GROUP BY address) WHERE n>1")
    cross_year = _one(db, "SELECT COUNT(*) FROM (SELECT address FROM records GROUP BY address HAVING MIN(year)<>MAX(year))")
    exact_duplicates = _one(db, "SELECT COALESCE(SUM(n-1),0) FROM (SELECT COUNT(*) n FROM records GROUP BY address,year,day,length,weight,count,looped,neighbors,income,label HAVING COUNT(*)>1)")
    features = []
    for feature in FEATURES:
        minimum, maximum, distinct, nulls = _one(db,
            f"SELECT MIN({feature}),MAX({feature}),COUNT(DISTINCT {feature}),COUNT(*)-COUNT({feature}) FROM records"
        )
        most = _one(db, f"SELECT MAX(n) FROM (SELECT COUNT(*) n FROM records GROUP BY {feature})")
        share = float(most[0] / rows)
        features.append({"feature": feature, "dtype": str(db.sql(f"SELECT {feature} FROM records LIMIT 0").types[0]),
                         "minimum": float(minimum), "maximum": float(maximum), "distinct": int(distinct),
                         "nulls": int(nulls), "modal_share": share,
                         "constant": distinct == 1, "near_constant_99pct": share >= 0.99})
    return {"source_rows": rows, "raw_labels_by_year": by_year,
            "raw_label_mapping": {label: ("white" if label == "white" else "ransomware")
                                  for label in sorted({item["raw_label"] for item in by_year})},
            "repeated_addresses": int(duplicates[0]), "duplicate_extra_rows": int(duplicates[1] or 0),
            "max_rows_per_address": int(duplicates[2] or 1), "cross_year_addresses": int(cross_year[0]),
            "exact_duplicate_extra_rows": int(exact_duplicates[0]),
            "features": features, "xgboost_scaling": "none; six raw audited numeric values",
            "excluded_from_features": ["address", "year", "day", "label"],
            "label_derived_feature": bool(set(FEATURES) & {"label", "address", "year", "day"})}


def _overlap(db: duckdb.DuckDBPyConnection, expression: str) -> dict[str, int]:
    if expression == "year":
        source = "SELECT address,MIN(CASE WHEN year<=2015 THEN 1 WHEN year=2016 THEN 2 ELSE 3 END) lo,MAX(CASE WHEN year<=2015 THEN 1 WHEN year=2016 THEN 2 ELSE 3 END) hi FROM records GROUP BY address"
    elif expression == "random":
        source = "SELECT address,MIN(CASE WHEN bucket=2 THEN 2 WHEN bucket=3 THEN 3 ELSE 1 END) lo,MAX(CASE WHEN bucket=2 THEN 2 WHEN bucket=3 THEN 3 ELSE 1 END) hi FROM assigned GROUP BY address"
    elif expression == "strict":
        source = "SELECT r.address,MIN(CASE WHEN r.year<=2015 AND f.first_year<=2015 THEN 1 WHEN r.year=2016 AND f.first_year=2016 THEN 2 WHEN r.year>=2017 AND f.first_year>=2017 THEN 3 ELSE NULL END) lo,MAX(CASE WHEN r.year<=2015 AND f.first_year<=2015 THEN 1 WHEN r.year=2016 AND f.first_year=2016 THEN 2 WHEN r.year>=2017 AND f.first_year>=2017 THEN 3 ELSE NULL END) hi FROM records r JOIN first_year f USING(address) GROUP BY r.address"
    elif expression == "family":
        source = "SELECT address,MIN(CASE WHEN year=2016 AND day<=240 THEN 1 WHEN year=2016 THEN 2 ELSE 3 END) lo,MAX(CASE WHEN year=2016 AND day<=240 THEN 1 WHEN year=2016 THEN 2 ELSE 3 END) hi FROM family_records GROUP BY address"
    else:
        raise ValueError("Unknown overlap experiment")
    result = _one(db, "SELECT COUNT(*) FROM (" + source + ") WHERE lo<>hi")
    return {"addresses_across_slices": int(result[0])}


def run(source: Path, strict_result: Path, strict_model: Path, output: Path) -> dict[str, Any]:
    """Audit the actual CSV, compare splits and evaluate only predeclared holds."""
    start = perf_counter()
    strict = json.loads(strict_result.read_text(encoding="utf-8"))
    if strict["status"] != "evaluated" or strict["data_sha256"][source.name] != file_sha256(source):
        raise ValueError("Strict result must match the diagnostic input")
    artifact = load_verified(strict_model)
    with duckdb.connect(":memory:") as db:
        relation = db.read_csv(str(source))
        if relation.columns != bitcoinheist.EXPECTED:
            raise ValueError("BitcoinHeist columns differ from audited layout")
        relation.create_view("records")
        audit = _audit(db)
        db.execute("CREATE TEMP TABLE first_year AS SELECT address,MIN(year) first_year FROM records GROUP BY address")
        strict_parts = {name: bitcoinheist._collect_slice(db, name, 2015, 2016)
                        for name in ("train", "validation", "test")}
        xval = strict_parts["validation"]["matrix"]
        xtest = strict_parts["test"]["matrix"]
        val_scores = artifact["calibration"].predict(artifact["model"].predict_proba(xval)[:, 1])
        test_scores = artifact["calibration"].predict(artifact["model"].predict_proba(xtest)[:, 1])
        fixed = fixed_precision_threshold(strict_parts["validation"]["target"], val_scores)
        strict_metrics = _metrics(strict_parts["test"]["target"], test_scores, fixed,
                                  float(strict_parts["train"]["target"].mean()))
        strict_diagnostic = {"splits": {name: _summary(part) for name, part in strict_parts.items()},
            "address_overlap": _overlap(db, "strict"), "metrics": strict_metrics,
            "phase4_f1_threshold": strict["comparison"]["validation_threshold"],
            "phase4_metrics": strict["comparison"]["xgboost"],
            "validation_positive_rate": float(strict_parts["validation"]["target"].mean()),
            "test_positive_rate": float(strict_parts["test"]["target"].mean()),
            "validation_precision_at_fixed_threshold": metric_values(strict_parts["validation"]["target"],
                val_scores, fixed if fixed is not None else float("inf"), K)["precision"]}
        mask = strict_parts["test"]["family"] != "princetonCerber"
        strict_diagnostic["phase4_without_cerber"] = metric_values(
            strict_parts["test"]["target"][mask], test_scores[mask],
            artifact["threshold"], K)
        strict_diagnostic["without_cerber"] = _metrics(strict_parts["test"]["target"][mask],
            test_scores[mask], fixed, float(strict_parts["train"]["target"].mean()))
        strict_diagnostic["cerber_only_positive_count"] = int(np.count_nonzero(
            strict_parts["test"]["family"] == "princetonCerber"))
        year_counts = [{"year": int(year), "positive": int(strict_parts["test"]["target"][m].sum()),
                        "rows": int(m.sum())} for year in sorted(set(strict_parts["test"]["year"]))
                       if (m := strict_parts["test"]["year"] == year).any()]
        strict_diagnostic["test_years"] = year_counts
        names, counts = np.unique(strict_parts["test"]["family"], return_counts=True)
        strict_diagnostic["test_family_counts"] = [
            {"family": str(name), "positives": int(count) if name != "white" else 0,
             "one_vs_rest_negatives": int(len(test_scores) - count) if name != "white" else int(count)}
            for name, count in zip(names, counts, strict=True)
        ]
        strict_diagnostic["unreliable_test_years_under_30_positives"] = [x["year"] for x in year_counts if x["positive"] < 30]
        year_parts = {"train": _arrays(db, "records", "year <= ?", [2015]),
                      "validation": _arrays(db, "records", "year = ?", [2016]),
                      "test": _arrays(db, "records", "year > ?", [2016])}
        year_experiment = _fit(year_parts)
        year_experiment["address_overlap"] = _overlap(db, "year")
        db.execute("CREATE TEMP TABLE assigned AS SELECT *,hash(row_number() OVER (), ?) % 10 AS bucket FROM records", [SEED])
        random_parts = {"train": _arrays(db, "assigned", "bucket = ? OR bucket = ?", [0, 1]),
                        "validation": _arrays(db, "assigned", "bucket = ?", [2]),
                        "test": _arrays(db, "assigned", "bucket = ?", [3])}
        # The remaining buckets belong in train; keep row-level 80/10/10 allocation.
        for bucket in range(4, 10):
            extra = _arrays(db, "assigned", "bucket = ?", [bucket])
            for key in random_parts["train"]:
                random_parts["train"][key] = np.concatenate((random_parts["train"][key], extra[key]))
        random_experiment = _fit(random_parts)
        random_experiment["address_overlap"] = _overlap(db, "random")
        families = sorted(set(strict_parts["validation"]["family"]) - {"white"})
        strict_eligible = [family for family in families if
            np.count_nonzero(strict_parts["train"]["family"] == family) >= MIN_FAMILY_POSITIVES and
            np.count_nonzero(strict_parts["validation"]["family"] == family) >= MIN_FAMILY_POSITIVES]
        db.execute("CREATE TEMP TABLE family_first AS SELECT address,MIN(year*1000+day) first_period FROM records WHERE year IN (2016,2017) GROUP BY address")
        db.execute("CREATE TEMP VIEW family_records AS SELECT r.* FROM records r JOIN family_first f USING(address) WHERE (r.year=2016 AND r.day<=240 AND f.first_period<=2016240) OR (r.year=2016 AND r.day>240 AND f.first_period>2016240) OR (r.year=2017 AND f.first_period>2016365)")
        strict_family_results = {family: _fit(strict_parts, family=family)
                                 for family in strict_eligible}
        family_parts = {"train": _arrays(db, "family_records", "year = ? AND day <= ?", [2016, 240]),
                        "validation": _arrays(db, "family_records", "year = ? AND day > ?", [2016, 240]),
                        "test": _arrays(db, "family_records", "year = ?", [2017])}
        family_results = {}
        for family in sorted(set(family_parts["train"]["family"]) - {"white"}):
            if all(np.count_nonzero(family_parts[name]["family"] == family) >= MIN_FAMILY_POSITIVES
                   for name in ("train", "validation")):
                family_results[family] = _fit(family_parts, family=family)
        grid = [{"n_estimators": 80, "max_depth": 2, "learning_rate": 0.05},
                {"n_estimators": 120, "max_depth": 4, "learning_rate": 0.05},
                {"n_estimators": 160, "max_depth": 3, "learning_rate": 0.1}]
        ytrain = strict_parts["train"]["target"]
        yval = strict_parts["validation"]["target"]
        candidates = []
        best_model = None
        best_score = -1.0
        for params in grid:
            model = XGBClassifier(**params, tree_method="hist", n_jobs=4, random_state=SEED,
                scale_pos_weight=float((ytrain == 0).sum() / (ytrain == 1).sum()), eval_metric="logloss")
            model.fit(strict_parts["train"]["matrix"], ytrain)
            val_raw = model.predict_proba(xval)[:, 1]
            quality = float(average_precision_score(yval, val_raw))
            candidates.append({"parameters": params, "validation_pr_auc": quality})
            if quality > best_score:
                best_model, best_score, best_val, best_params = model, quality, val_raw, params
        assert best_model is not None
        calibrator = IsotonicRegression(out_of_bounds="clip").fit(best_val, yval)
        chosen_val = calibrator.predict(best_val)
        chosen_threshold = fixed_precision_threshold(yval, chosen_val)
        chosen_test = calibrator.predict(best_model.predict_proba(xtest)[:, 1])
        tuning = {"candidates": candidates, "selected_parameters": best_params,
                  "selection_metric": "validation_raw_pr_auc", "selected_validation_pr_auc": best_score,
                  "test": _metrics(strict_parts["test"]["target"], chosen_test, chosen_threshold,
                                   float(ytrain.mean()))}
        family_overlap = _overlap(db, "family")
    if strict_diagnostic["address_overlap"]["addresses_across_slices"] or family_overlap["addresses_across_slices"]:
        raise AssertionError("Address-disjoint diagnostic split has overlap")
    result = {"status": "evaluated", "data_source": "real_public", "seed": SEED,
              "data_sha256": strict["data_sha256"], "strict_model_file_sha256": strict["model_file_sha256"], "audit": audit, "strict": strict_diagnostic,
              "year_with_address_overlap": year_experiment, "random_row": random_experiment,
              "family_strict_eligible": strict_eligible,
              "family_strict_models": strict_family_results, "family_alternative_split":
                  {"description": "2016 days 1-240 train, 2016 days 241-365 validation, 2017 test; independent diagnostic split",
                   "minimum_train_and_validation_positives": MIN_FAMILY_POSITIVES,
                   "address_overlap": family_overlap, "models": family_results},
              "validation_only_tuning": tuning, "elapsed_seconds": round(perf_counter() - start, 3),
              "cumulative_process_peak_mib": round(peak_ram_mib(), 1)}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True), flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=BACKEND / "data/external/bitcoinheist/BitcoinHeistData.csv")
    parser.add_argument("--strict-result", type=Path, default=BACKEND / "data/analysis/real_eval_bitcoinheist.json")
    parser.add_argument("--strict-model", type=Path, default=BACKEND / "models/realdata/bitcoinheist")
    parser.add_argument("--output", type=Path, default=BACKEND / "data/analysis/bitcoinheist_diagnostics.json")
    args = parser.parse_args()
    run(args.source, args.strict_result, args.strict_model, args.output)


if __name__ == "__main__":
    main()
