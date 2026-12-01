"""Chronological transaction benchmark for the audited Elliptic CSV layout."""

from pathlib import Path
from typing import Any

import polars as pl
from app.ml.realdata.common import SEED, metric_values, save_verified, train_models

FEATURES = [f"column_{index}" for index in range(2, 95)]


def read_labeled(directory: Path) -> pl.DataFrame:
    """Project and filter a lazy 690 MB scan before materializing labeled rows."""
    source = directory / "elliptic_txs_features.csv"
    classes = directory / "elliptic_txs_classes.csv"
    raw = pl.scan_csv(source, has_header=False, infer_schema_length=1000)
    schema = raw.collect_schema()
    expected = [f"column_{index}" for index in range(167)]
    if list(schema) != expected or not all(
        schema[name].is_numeric() for name in expected
    ):
        raise ValueError("Elliptic features do not match the audited 167-column layout")
    labels = pl.scan_csv(classes)
    if list(labels.collect_schema()) != ["txId", "class"]:
        raise ValueError("Elliptic classes do not match the audited layout")
    frame = (
        raw.select(
            pl.col("column_0").alias("txId"),
            pl.col("column_1").alias("step"),
            *FEATURES,
        )
        .join(labels, on="txId", how="inner")
        .filter(pl.col("class").is_in(["1", "2"]))
        .with_columns((pl.col("class") == "1").cast(pl.Int8).alias("target"))
        .drop("class")
        .collect()
    )
    if frame["txId"].n_unique() != len(frame) or frame.null_count().sum_horizontal().item():
        raise ValueError("Elliptic labeled rows contain duplicate IDs or missing values")
    return frame


def evaluate(
    directory: Path,
    models: Path,
    *,
    fit_through: int = 28,
    validation_through: int = 34,
    k: int = 100,
    estimators: int = 120,
) -> dict[str, Any]:
    """Fit before validation and evaluate only on later known-label steps."""
    frame = read_labeled(directory)
    first_step = int(str(frame["step"].min()))
    last_step = int(str(frame["step"].max()))
    if not first_step <= fit_through < validation_through < last_step:
        raise ValueError("Invalid Elliptic chronological boundaries")
    parts = {
        "train": frame.filter(pl.col("step") <= fit_through).sort("txId"),
        "validation": frame.filter(
            (pl.col("step") > fit_through)
            & (pl.col("step") <= validation_through)
        ).sort("txId"),
        "test": frame.filter(pl.col("step") > validation_through).sort("txId"),
    }
    if any(part.is_empty() for part in parts.values()):
        raise ValueError("Elliptic split is empty")
    ids = [set(part["txId"].to_list()) for part in parts.values()]
    if ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2]:
        raise AssertionError("Elliptic transaction crossed split")
    matrices = {key: part.select(FEATURES).to_numpy() for key, part in parts.items()}
    labels = {key: part["target"].to_numpy() for key, part in parts.items()}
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
    per_step = [
        {"step": step, **metric_values(labels["test"][mask], scores[mask], artifact["threshold"], k)}
        for step in sorted(test["step"].unique().to_list())
        if (mask := test["step"].to_numpy() == step).any()
    ]
    early = test["step"].to_numpy() <= 42
    late = ~early
    early_metrics = metric_values(labels["test"][early], scores[early], artifact["threshold"], k)
    late_metrics = metric_values(labels["test"][late], scores[late], artifact["threshold"], k)
    splits = {
        name: {
            "first_step": int(str(part["step"].min())),
            "last_step": int(str(part["step"].max())),
            "rows": len(part),
            "positive": int(part["target"].sum()),
            "negative": len(part) - int(part["target"].sum()),
        }
        for name, part in parts.items()
    }
    card = save_verified(
        models,
        artifact,
        source_files=[
            directory / "elliptic_txs_features.csv",
            directory / "elliptic_txs_classes.csv",
        ],
        features=FEATURES,
        splits=splits,
        metrics=comparison["xgboost"],
        seed=SEED,
    )
    return {
        "status": "evaluated",
        "data_source": "real_public",
        "unit": "transaction",
        "model": "XGBoost",
        "feature_count": len(FEATURES),
        "splits": splits,
        "comparison": comparison,
        "per_step": per_step,
        "early_test_steps_35_42": early_metrics,
        "late_test_steps_43_49": late_metrics,
        "late_recall_decline": bool(
            float(str(late_metrics["recall"]))
            < float(str(early_metrics["recall"])) / 2
        ),
        "model_file_sha256": card["model_file_sha256"],
        "data_sha256": card["data_sha256"],
    }
