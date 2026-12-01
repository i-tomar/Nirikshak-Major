"""Chunked address benchmark for the audited BitcoinHeist CSV layout."""

from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from app.ml.realdata.common import SEED, metric_values, save_verified, train_models

FEATURES = ["length", "weight", "count", "looped", "neighbors", "income"]
EXPECTED = ["address", "year", "day", *FEATURES, "label"]
BATCH_VECTORS = 48


def _collect_slice(
    db: duckdb.DuckDBPyConnection,
    name: str,
    fit_through: int,
    validation_year: int,
) -> dict[str, np.ndarray]:
    """Stream bounded Arrow record batches, retaining only model arrays."""
    queries = {
        "train": (
            """SELECT r.year,r.label,r.length,r.weight,r.count,r.looped,r.neighbors,r.income
            FROM records r JOIN first_year f USING(address)
            WHERE r.year <= ? AND f.first_year <= ?
            ORDER BY r.year,r.day,r.address,r.length,r.weight,r.count,
                     r.looped,r.neighbors,r.income,r.label""",
            [fit_through, fit_through],
        ),
        "validation": (
            """SELECT r.year,r.label,r.length,r.weight,r.count,r.looped,r.neighbors,r.income
            FROM records r JOIN first_year f USING(address)
            WHERE r.year > ? AND r.year <= ? AND f.first_year > ? AND f.first_year <= ?
            ORDER BY r.year,r.day,r.address,r.length,r.weight,r.count,
                     r.looped,r.neighbors,r.income,r.label""",
            [fit_through, validation_year, fit_through, validation_year],
        ),
        "test": (
            """SELECT r.year,r.label,r.length,r.weight,r.count,r.looped,r.neighbors,r.income
            FROM records r JOIN first_year f USING(address)
            WHERE r.year > ? AND f.first_year > ?
            ORDER BY r.year,r.day,r.address,r.length,r.weight,r.count,
                     r.looped,r.neighbors,r.income,r.label""",
            [validation_year, validation_year],
        ),
    }
    query, values = queries[name]
    db.execute(query, values)
    matrices: list[np.ndarray] = []
    labels: list[np.ndarray] = []
    families: list[np.ndarray] = []
    years: list[np.ndarray] = []
    while True:
        chunk = db.fetch_df_chunk(vectors_per_chunk=BATCH_VECTORS)
        if chunk.empty:
            break
        matrices.append(chunk[FEATURES].to_numpy(dtype=float))
        family = chunk["label"].to_numpy(dtype=str)
        families.append(family)
        labels.append((family != "white").astype(np.int8))
        years.append(chunk["year"].to_numpy(dtype=np.int16))
    if not matrices:
        raise ValueError(f"BitcoinHeist {name} split is empty")
    return {
        "matrix": np.concatenate(matrices),
        "target": np.concatenate(labels),
        "family": np.concatenate(families),
        "year": np.concatenate(years),
    }


def evaluate(
    path: Path,
    models: Path,
    *,
    fit_through: int = 2015,
    validation_year: int = 2016,
    k: int = 100,
    estimators: int = 120,
    shap_rows: int = 256,
) -> dict[str, Any]:
    """Fit on early years after excluding all cross-slice repeated addresses."""
    if fit_through >= validation_year or shap_rows < 1 or shap_rows > 2_000:
        raise ValueError("Invalid BitcoinHeist split or SHAP cap")
    with duckdb.connect(":memory:") as db:
        relation = db.read_csv(str(path))
        if relation.columns != EXPECTED:
            raise ValueError("BitcoinHeist columns differ from audited layout")
        relation.create_view("records")
        db.execute(
            "CREATE TEMP TABLE first_year AS "
            "SELECT address, MIN(year) AS first_year FROM records GROUP BY address"
        )
        source_count = db.execute("SELECT COUNT(*) FROM records").fetchone()
        if source_count is None:
            raise ValueError("BitcoinHeist source count unavailable")
        source_rows = int(source_count[0])
        parts = {
            name: _collect_slice(db, name, fit_through, validation_year)
            for name in ("train", "validation", "test")
        }
    matrices = {name: part["matrix"] for name, part in parts.items()}
    labels = {name: part["target"] for name, part in parts.items()}
    artifact, comparison = train_models(
        matrices["train"],
        labels["train"],
        matrices["validation"],
        labels["validation"],
        matrices["test"],
        labels["test"],
        k=k,
        estimators=estimators,
    )
    test = parts["test"]
    scores = artifact["test_scores"]
    predicted = scores >= artifact["threshold"]
    per_family = [
        {
            "family": name,
            "rows": int(mask.sum()),
            "recall": float(predicted[mask].mean()),
        }
        for name in sorted(set(test["family"]) - {"white"})
        if (mask := test["family"] == name).any()
    ]
    per_year = [
        {
            "year": int(year),
            **metric_values(test["target"][mask], scores[mask], artifact["threshold"], k),
        }
        for year in sorted(set(test["year"]))
        if (mask := test["year"] == year).any()
    ]
    import shap  # type: ignore[import-untyped]

    sample = matrices["test"][: min(shap_rows, len(matrices["test"]))]
    importance = np.abs(shap.TreeExplainer(artifact["model"]).shap_values(sample)).mean(
        axis=0
    )
    top_features = [
        {"feature": FEATURES[index], "mean_abs_shap": float(importance[index])}
        for index in np.argsort(-importance, kind="stable")
    ]
    splits = {
        name: {
            "first_year": int(part["year"].min()),
            "last_year": int(part["year"].max()),
            "rows": len(part["target"]),
            "positive": int(part["target"].sum()),
            "negative": int(len(part["target"]) - part["target"].sum()),
        }
        for name, part in parts.items()
    }
    card = save_verified(
        models,
        artifact,
        source_files=[path],
        features=FEATURES,
        splits=splits,
        metrics=comparison["xgboost"],
        seed=SEED,
    )
    return {
        "status": "evaluated",
        "data_source": "real_public",
        "unit": "address_observation",
        "model": "XGBoost",
        "feature_count": len(FEATURES),
        "source_rows": source_rows,
        "excluded_cross_slice_rows": source_rows - sum(
            part["rows"] for part in splits.values()
        ),
        "splits": splits,
        "comparison": comparison,
        "per_family": per_family,
        "per_year": per_year,
        "shap_sample_rows": len(sample),
        "shap_top_features": top_features,
        "model_file_sha256": card["model_file_sha256"],
        "data_sha256": card["data_sha256"],
    }
