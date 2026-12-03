"""Bounded verified Tree SHAP and population-deviation explanations."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
from app.ml.explanation_models import (
    AlertExplanation,
    DeviationItem,
    SignedContribution,
)
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.supervised import FEATURES, file_sha256, load_supervised

DEFAULT_TOP_K = 2_000
MAX_TOP_K = 5_000
DEFAULT_BACKGROUND = 32
MAX_BACKGROUND = 128
SEED = 42



def deviation_explanations(
    population: pl.DataFrame, selected: pl.DataFrame, limit: int = 5
) -> dict[str, list[DeviationItem]]:
    """Report per-feature empirical percentile distances, not model attribution."""
    if not 1 <= limit <= 8:
        raise ValueError("Invalid deviation limit")
    ordered = population.sort("wallet_address")
    vectors = ordered.select(NUMERICAL_FEATURE_NAMES).to_numpy().astype(float)
    selected_vectors = selected.select(NUMERICAL_FEATURE_NAMES).to_numpy().astype(float)
    sorted_columns = [np.sort(vectors[:, index]) for index in range(vectors.shape[1])]
    result: dict[str, list[DeviationItem]] = {}
    for address, row in zip(selected["wallet_address"], selected_vectors, strict=True):
        values = []
        for index, feature in enumerate(NUMERICAL_FEATURE_NAMES):
            percentile = 100 * float(np.searchsorted(sorted_columns[index], row[index], side="right")) / len(vectors)
            values.append(DeviationItem(
                feature=feature, value=float(row[index]), population_percentile=percentile,
                deviation_from_median=abs(percentile - 50),
            ))
        result[str(address)] = sorted(
            values, key=lambda item: (-item.deviation_from_median, item.feature)
        )[:limit]
    return result


def explain_top_k(
    leads: pl.DataFrame, features: pl.DataFrame, model_dir: Path | None,
    data_path: Path, *, top_k: int = DEFAULT_TOP_K,
    background_rows: int = DEFAULT_BACKGROUND,
) -> tuple[dict[str, AlertExplanation], list[dict[str, Any]]]:
    """Verify model bytes and input hash, then explain only ranked top-K rows."""
    if not 1 <= top_k <= MAX_TOP_K or not 1 <= background_rows <= MAX_BACKGROUND:
        raise ValueError("Invalid explanation cap")
    selected = leads.sort(["priority_score", "wallet_address"], descending=[True, False]).head(top_k)
    selected_features = selected.select("wallet_address").join(features, on="wallet_address")
    deviations = deviation_explanations(features, selected_features)
    result = {
        address: AlertExplanation(status="model_not_available", deviation_explanation=items)
        for address, items in deviations.items()
    }
    if model_dir is None:
        return result, []
    card = json.loads((model_dir / "model_card.json").read_text(encoding="utf-8"))
    if file_sha256(data_path) != card["data_sha256"]:
        raise ValueError("Explanation model input hash mismatch")
    loaded = load_supervised(model_dir)
    import shap  # type: ignore[import-untyped]

    ordered = features.sort("wallet_address")
    population_matrix = ordered.select(FEATURES).to_numpy().astype(float)
    generator = np.random.default_rng(SEED)
    sample_indices = np.sort(generator.choice(
        len(population_matrix), min(background_rows, len(population_matrix)), replace=False
    ))
    background = population_matrix[sample_indices]
    matrix = selected_features.select(FEATURES).to_numpy().astype(float)
    explainer = shap.TreeExplainer(
        loaded["model"], data=background, feature_perturbation="interventional",
        model_output="raw",
    )
    shap_values = np.asarray(explainer.shap_values(matrix), dtype=float)
    base = float(np.asarray(explainer.expected_value).reshape(-1)[0])
    raw_margin = loaded["model"].predict(matrix, output_margin=True)
    importance = np.abs(shap_values).mean(axis=0)
    ranking = sorted(range(len(FEATURES)), key=lambda index: (-importance[index], FEATURES[index]))
    for address, values, row, margin in zip(
        selected_features["wallet_address"], shap_values, matrix, raw_margin, strict=True
    ):
        top = sorted(range(len(FEATURES)), key=lambda index: (-abs(values[index]), FEATURES[index]))[:8]
        result[str(address)] = AlertExplanation(
            status="explained", method="Tree SHAP raw margin",
            base_value=base, model_output=float(margin), all_shap_sum=float(values.sum()),
            top_contributions=[SignedContribution(
                feature=FEATURES[index], value=float(row[index]), shap=float(values[index])
            ) for index in top],
            model_version=str(card["model_version"]),
            model_file_sha256=str(card["model_file_sha256"]),
            deviation_explanation=deviations[str(address)],
        )
    feature_importance = [
        {"name": FEATURES[index], "importance": float(importance[index]), "rank": rank}
        for rank, index in enumerate(ranking, start=1)
    ]
    return result, feature_importance
