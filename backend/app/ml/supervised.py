"""Offline, grouped chronological XGBoost training and verified loading."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import joblib  # type: ignore[import-untyped]
import numpy as np
import polars as pl
from app.ml.features import ADDITIONAL_FEATURE_NAMES, NUMERICAL_FEATURE_NAMES
from app.ml.risk import scoring_weights
from app.ml.sparse import DNA_COMPONENTS, build_dna_table, fit_pattern_centroids
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from sklearn.metrics import average_precision_score, roc_auc_score  # type: ignore[import-untyped]
from xgboost import XGBClassifier

MODEL_VERSION = "3b-1"
# Global fee normalization and full-cluster aggregates can include later events.
EXCLUDED = {
    "fee_rate_z_score",
    "entity_cluster_size",
    "entity_cluster_volume",
    "shared_asn_neighbor_count",
    "inferred_link_count",
    "pattern_peeling",
    "pattern_coinjoin",
    "pattern_fanin",
    "pattern_fanout",
    "pattern_multihop",
    "pattern_burst",
}
FEATURES = [
    name
    for name in NUMERICAL_FEATURE_NAMES + ADDITIONAL_FEATURE_NAMES
    if name not in EXCLUDED
]


def file_sha256(path: Path) -> str:
    """Hash large inputs without retaining their bytes in memory."""
    digest = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def attach_feature_time(features: pl.DataFrame, data_path: Path) -> pl.DataFrame:
    """Set each row time to its latest wallet or correlation observation."""
    correlations = data_path.parent / "correlations.parquet"
    if not correlations.is_file():
        return features.with_columns(pl.col("last_seen").alias("feature_time"))
    observed = (
        pl.scan_parquet(correlations)
        .group_by("wallet_address")
        .agg(pl.col("observation_timestamp").max().alias("latest_observation"))
        .collect()
    )
    return (
        features.join(observed, on="wallet_address", how="left")
        .with_columns(
            pl.max_horizontal(
                pl.col("last_seen").str.to_datetime(time_zone="UTC"),
                pl.col("latest_observation").str.to_datetime(time_zone="UTC"),
            )
            .dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            .alias("feature_time")
        )
        .drop("latest_observation")
    )


def chronological_group_split(
    frame: pl.DataFrame, train_fraction: float = 0.6,
    validation_fraction: float = 0.2,
) -> pl.DataFrame:
    """Assign complete groups by latest event, keeping equal times together."""
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1 or train_fraction + validation_fraction >= 1:
        raise ValueError("Invalid chronological split fractions")
    time_column = "feature_time" if "feature_time" in frame.columns else "last_seen"
    groups = (
        frame.group_by("entity_cluster_id")
        .agg(
            pl.col(time_column).max().alias("group_last"),
        )
        .sort(["group_last", "entity_cluster_id"])
    )
    if len(groups) < 3:
        raise ValueError("At least three entity clusters are required")
    n = len(groups)
    train_end = max(1, int(n * train_fraction))
    validation_end = max(train_end + 1, int(n * (train_fraction + validation_fraction)))
    boundaries = [
        groups["group_last"][train_end - 1],
        groups["group_last"][validation_end - 1],
    ]
    groups = groups.with_columns(
        pl.when(pl.col("group_last") <= boundaries[0])
        .then(pl.lit("train"))
        .when(pl.col("group_last") <= boundaries[1])
        .then(pl.lit("validation"))
        .otherwise(pl.lit("test"))
        .alias("split")
    )
    result = frame.join(
        groups.select("entity_cluster_id", "split"), on="entity_cluster_id"
    )
    if (
        result.group_by("entity_cluster_id")
        .agg(pl.col("split").n_unique())
        .select(pl.col("split").max())
        .item()
        != 1
    ):
        raise AssertionError("Entity group crossed a split")
    return result


def training_labels(path: Path) -> set[str]:
    """Read synthetic labels only in the offline training module."""
    truth = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(truth.get("wallets"), dict):
        raise TypeError("Invalid training labels")
    return {
        wallet
        for wallet, record in truth["wallets"].items()
        if record.get("label") == "suspicious"
    }


def train_dna_centroids(
    features: pl.DataFrame, labels_path: Path, data_path: Path,
    output: Path,
) -> dict[str, Any]:
    """Fit pattern fingerprints from complete training groups and labels only."""
    split = chronological_group_split(attach_feature_time(features, data_path))
    training_wallets = set(split.filter(pl.col("split") == "train")["wallet_address"].to_list())
    truth = json.loads(labels_path.read_text(encoding="utf-8"))
    pattern_labels = {}
    for wallet in sorted(training_wallets):
        record = truth.get("wallets", {}).get(wallet, {})
        if record.get("label") != "suspicious":
            continue
        cluster = str(record.get("cluster_id", ""))
        for prefix, name in (("cluster_peeling", "peeling"),
                             ("cluster_coinjoin", "coinjoin"),
                             ("cluster_fanin", "fanin"),
                             ("cluster_rapid_multihop", "rapid_multihop")):
            if cluster.startswith(prefix):
                pattern_labels[wallet] = name
                break
    dna = build_dna_table(data_path, data_path.parent / "correlations.parquet")
    vectors = {str(row["wallet_address"]): {name: float(row[name]) for name in DNA_COMPONENTS}
               for row in dna.filter(pl.col("wallet_address").is_in(sorted(training_wallets))).to_dicts()}
    centroids = fit_pattern_centroids(vectors, training_wallets, pattern_labels)
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / "dna_centroids.json"
    artifact.write_text(json.dumps(centroids, sort_keys=True), encoding="utf-8")
    model_card = json.loads((output / "model_card.json").read_text(encoding="utf-8"))
    card = {"data_sha256": file_sha256(data_path),
            "model_file_sha256": model_card["model_file_sha256"],
            "centroid_file_sha256": file_sha256(artifact),
            "components": list(DNA_COMPONENTS), "training_wallet_count": len(training_wallets),
            "labelled_training_wallet_count": len(pattern_labels), "seed": 42}
    (output / "dna_centroid_card.json").write_text(
        json.dumps(card, sort_keys=True, indent=2), encoding="utf-8")
    return card


def _metrics(y: np.ndarray, scores: np.ndarray) -> dict[str, float | None]:
    if len(np.unique(y)) < 2:
        return {"pr_auc": None, "roc_auc": None}
    return {
        "pr_auc": float(average_precision_score(y, scores)),
        "roc_auc": float(roc_auc_score(y, scores)),
    }


def train_supervised(
    features: pl.DataFrame,
    labels_path: Path,
    data_path: Path,
    output: Path,
    *,
    seed: int = 42,
    shuffled: bool = False,
    train_fraction: float = 0.6,
    validation_fraction: float = 0.2,
) -> dict[str, Any]:
    """Fit on training groups, calibrate on validation, evaluate once on test."""
    split = chronological_group_split(attach_feature_time(features, data_path),
                                      train_fraction, validation_fraction)
    positives = training_labels(labels_path)
    parts = {
        name: split.filter(pl.col("split") == name).sort("wallet_address")
        for name in ("train", "validation", "test")
    }
    if any(part.is_empty() for part in parts.values()):
        raise ValueError("Chronological split has an empty slice")
    matrices = {
        name: part.select(FEATURES).to_numpy().astype(float)
        for name, part in parts.items()
    }
    labels = {
        name: np.array(
            [int(wallet in positives) for wallet in part["wallet_address"]], dtype=int
        )
        for name, part in parts.items()
    }
    if shuffled:
        generator = np.random.default_rng(seed)
        labels["train"] = generator.permutation(labels["train"])
        labels["validation"] = generator.permutation(labels["validation"])
    if any(len(np.unique(labels[name])) < 2 for name in ("train", "validation")):
        raise ValueError("Training and validation require both classes")
    negatives = int((labels["train"] == 0).sum())
    positives_train = int(labels["train"].sum())
    parameters = {
        "n_estimators": 120,
        "max_depth": 3,
        "learning_rate": 0.05,
        "subsample": 1.0,
        "colsample_bytree": 1.0,
        "n_jobs": 1,
        "random_state": seed,
        "scale_pos_weight": negatives / positives_train,
        "eval_metric": "logloss",
    }
    model = XGBClassifier(**parameters)
    model.fit(matrices["train"], labels["train"])
    calibration = IsotonicRegression(out_of_bounds="clip")
    calibration.fit(
        model.predict_proba(matrices["validation"])[:, 1], labels["validation"]
    )
    test_scores = calibration.predict(model.predict_proba(matrices["test"])[:, 1])
    boundaries = {
        name: {
            "first": part["first_seen"].min(),
            "last": part["feature_time"].max(),
            "clusters": part["entity_cluster_id"].n_unique(),
            "positive": int(labels[name].sum()),
            "negative": int((labels[name] == 0).sum()),
        }
        for name, part in parts.items()
    }
    card: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "data_source": "synthetic",
        "data_sha256": file_sha256(data_path),
        "features": FEATURES,
        "parameters": parameters,
        "score_weights": scoring_weights(),
        "seed": seed,
        "splits": boundaries,
        "trained_at": datetime.now(UTC).isoformat(),
        "test_metrics": _metrics(labels["test"], test_scores),
        "model_file_sha256": "",
        "label_shuffle_control": shuffled,
    }
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / (
        "shuffled_model.joblib" if shuffled else "supervised_model.joblib"
    )
    training_scores = calibration.predict(model.predict_proba(matrices["train"])[:, 1])
    training_seeds = sorted(
        parts["train"]
        .filter(
            pl.Series(np.logical_and(labels["train"] == 1, training_scores >= 0.9))
        )["wallet_address"]
        .to_list()
    )
    joblib.dump(
        {"model": model, "calibration": calibration, "training_seeds": training_seeds},
        artifact,
    )
    card["model_file_sha256"] = file_sha256(artifact)
    (output / ("shuffled_card.json" if shuffled else "model_card.json")).write_text(
        json.dumps(card, indent=2, sort_keys=True), encoding="utf-8"
    )
    return card


def load_supervised(directory: Path) -> dict[str, Any]:
    """Refuse to deserialize a model whose bytes differ from its card."""
    card = json.loads((directory / "model_card.json").read_text(encoding="utf-8"))
    artifact = directory / "supervised_model.joblib"
    if file_sha256(artifact) != card["model_file_sha256"]:
        raise ValueError("Supervised model hash mismatch")
    if card["features"] != FEATURES or card["model_version"] != MODEL_VERSION:
        raise ValueError("Supervised model card mismatch")
    return joblib.load(artifact)


def score_supervised(
    features: pl.DataFrame, directory: Path, data_path: Path
) -> pl.DataFrame:
    """Score only with a verified model trained on the same normalized data."""
    card = json.loads((directory / "model_card.json").read_text(encoding="utf-8"))
    if file_sha256(data_path) != card["data_sha256"]:
        raise ValueError("Supervised model data hash mismatch")
    artifact = load_supervised(directory)
    model = artifact["model"]
    calibration = artifact["calibration"]
    ordered = features.sort("wallet_address")
    matrix = ordered.select(FEATURES).to_numpy().astype(float)
    values = calibration.predict(model.predict_proba(matrix)[:, 1])
    return ordered.select("wallet_address").with_columns(
        pl.Series("supervised_probability", values)
    )
