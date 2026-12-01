"""Shared, offline model evaluation helpers for real public labels."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import joblib  # type: ignore[import-untyped]
import numpy as np
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from sklearn.metrics import (  # type: ignore[import-untyped]
    average_precision_score,
    precision_recall_curve,
)
from sklearn.pipeline import make_pipeline  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]
from xgboost import XGBClassifier

SEED = 42


def file_sha256(path: Path) -> str:
    """Hash a source or model without loading the whole file."""
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def metric_values(
    truth: np.ndarray, scores: np.ndarray, threshold: float, k: int
) -> dict[str, float | int | None]:
    """Report positive-class test metrics, including a deterministic top-K."""
    labels = truth.astype(bool)
    predicted = scores >= threshold
    tp = np.count_nonzero(predicted & labels)
    fp = np.count_nonzero(predicted & ~labels)
    fn = np.count_nonzero(~predicted & labels)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    actual_k = min(k, len(truth))
    order = np.argsort(-scores, kind="stable")[:actual_k]
    return {
        "rows": len(truth),
        "positive": int(labels.sum()),
        "pr_auc": (
            float(average_precision_score(truth, scores))
            if 0 < labels.sum() < len(labels)
            else None
        ),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "precision_at_k": float(labels[order].mean()) if actual_k else None,
        "k": actual_k,
    }


def validation_threshold(truth: np.ndarray, scores: np.ndarray) -> float:
    """Choose the positive-class F1 threshold from validation only."""
    if len(np.unique(truth)) < 2:
        raise ValueError("Validation needs both classes")
    precision, recall, thresholds = precision_recall_curve(truth, scores)
    f1 = 2 * precision[:-1] * recall[:-1] / np.maximum(
        precision[:-1] + recall[:-1], 1e-12
    )
    return float(thresholds[int(np.argmax(f1))])


def train_models(
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_validation: np.ndarray,
    y_validation: np.ndarray,
    x_test: np.ndarray,
    y_test: np.ndarray,
    *,
    k: int = 100,
    estimators: int = 120,
    seed: int = SEED,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fit XGBoost and logistic baseline, calibrating on validation only."""
    if any(len(np.unique(y)) < 2 for y in (y_train, y_validation)):
        raise ValueError("Train and validation need both classes")
    weight = float((y_train == 0).sum() / (y_train == 1).sum())
    parameters: dict[str, Any] = {
        "n_estimators": estimators,
        "max_depth": 4,
        "learning_rate": 0.05,
        "subsample": 1.0,
        "colsample_bytree": 1.0,
        "tree_method": "hist",
        "n_jobs": 4,
        "random_state": seed,
        "scale_pos_weight": weight,
        "eval_metric": "logloss",
    }
    model = XGBClassifier(**parameters)
    model.fit(x_train, y_train)
    raw_validation = model.predict_proba(x_validation)[:, 1]
    calibration = IsotonicRegression(out_of_bounds="clip")
    calibration.fit(raw_validation, y_validation)
    validation_scores = calibration.predict(raw_validation)
    threshold = validation_threshold(y_validation, validation_scores)
    scores = calibration.predict(model.predict_proba(x_test)[:, 1])

    simple = make_pipeline(
        StandardScaler(),
        LogisticRegression(
            max_iter=300, class_weight="balanced", random_state=seed
        ),
    )
    simple.fit(x_train, y_train)
    simple_validation = simple.predict_proba(x_validation)[:, 1]
    simple_calibration = IsotonicRegression(out_of_bounds="clip")
    simple_calibration.fit(simple_validation, y_validation)
    simple_threshold = validation_threshold(
        y_validation, simple_calibration.predict(simple_validation)
    )
    simple_scores = simple_calibration.predict(simple.predict_proba(x_test)[:, 1])

    rng = np.random.default_rng(seed)
    shuffled_train = rng.permutation(y_train)
    shuffled_validation = rng.permutation(y_validation)
    shuffled_model = XGBClassifier(**parameters)
    shuffled_model.fit(x_train, shuffled_train)
    shuffled_calibration = IsotonicRegression(out_of_bounds="clip")
    shuffled_calibration.fit(
        shuffled_model.predict_proba(x_validation)[:, 1], shuffled_validation
    )
    shuffled_scores = shuffled_calibration.predict(
        shuffled_model.predict_proba(x_test)[:, 1]
    )
    prevalence = float(y_train.mean())
    results: dict[str, Any] = {
        "xgboost": metric_values(y_test, scores, threshold, k),
        "logistic_regression": metric_values(
            y_test, simple_scores, simple_threshold, k
        ),
        "trivial_prevalence": metric_values(
            y_test, np.full(len(y_test), prevalence), 1.0, k
        ),
        "label_shuffle": metric_values(y_test, shuffled_scores, 0.5, k),
        "validation_threshold": threshold,
        "logistic_validation_threshold": simple_threshold,
        "train_prevalence": prevalence,
        "test_prevalence": float(y_test.mean()),
    }
    return {
        "model": model,
        "calibration": calibration,
        "threshold": threshold,
        "parameters": parameters,
        "test_scores": scores,
    }, results


def save_verified(
    directory: Path,
    artifact: dict[str, Any],
    *,
    source_files: list[Path],
    features: list[str],
    splits: dict[str, Any],
    metrics: dict[str, Any],
    seed: int = SEED,
) -> dict[str, Any]:
    """Save benchmark artifact and a card that authenticates its exact bytes."""
    directory.mkdir(parents=True, exist_ok=True)
    model_file = directory / "model.joblib"
    joblib.dump(
        {key: artifact[key] for key in ("model", "calibration", "threshold")},
        model_file,
    )
    card = {
        "data_source": "real_public",
        "data_sha256": {path.name: file_sha256(path) for path in source_files},
        "model_file_sha256": file_sha256(model_file),
        "features": features,
        "parameters": artifact["parameters"],
        "seed": seed,
        "splits": splits,
        "test_metrics": metrics,
        "trained_at": datetime.now(UTC).isoformat(),
    }
    (directory / "model_card.json").write_text(
        json.dumps(card, indent=2, sort_keys=True), encoding="utf-8"
    )
    return card


def load_verified(directory: Path) -> dict[str, Any]:
    """Reject model bytes that do not match the saved card before deserializing."""
    card = json.loads((directory / "model_card.json").read_text(encoding="utf-8"))
    model_file = directory / "model.joblib"
    if file_sha256(model_file) != card["model_file_sha256"]:
        raise ValueError("Real-data model hash mismatch")
    return joblib.load(model_file)
