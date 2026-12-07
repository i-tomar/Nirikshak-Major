"""Known-answer checks for the Phase 7 evaluation primitives."""

import numpy as np
import polars as pl
import pytest
from app.ml.evaluation_metrics import (
    calibration_bins,
    choose_threshold,
    cluster_bootstrap,
    metric_values,
    paired_cluster_bootstrap,
    paired_cluster_bootstrap_all,
    precision_recall_at_k,
)

import scripts.evaluate as evaluation
from scripts.evaluate import _expansion_scores, _hash_rankings, evaluate_one


def test_precision_recall_known_ranking() -> None:
    labels = np.array([1, 0, 1, 0])
    scores = np.array([0.9, 0.8, 0.7, 0.6])
    assert precision_recall_at_k(labels, scores, 2) == (0.5, 0.5)
    assert precision_recall_at_k(labels, scores, 3) == (2 / 3, 1.0)
    assert metric_values(labels, scores, 0.75, [2])["false_positive_rate"] == 0.5
    for k in (1, 2, 3, 4, 8):
        precision, recall = precision_recall_at_k(labels, scores, k)
        values = metric_values(labels, scores, 0.75, [k])
        assert values[f"precision_at_{k}"] == precision
        assert values[f"recall_at_{k}"] == recall


def test_validation_threshold_matches_exhaustive_reference() -> None:
    generator = np.random.default_rng(731)
    for size in (4, 9, 31):
        for _ in range(10):
            labels = generator.integers(0, 2, size)
            scores = generator.integers(0, 8, size) / 7
            candidates = np.unique(np.r_[scores, 1.0])
            expected = max(candidates, key=lambda threshold: (
                2 * int(np.sum((scores >= threshold) & (labels == 1))) /
                max(1, int(np.sum(scores >= threshold)) + int(labels.sum())),
                threshold))
            assert choose_threshold(labels, scores) == expected


def test_cluster_bootstrap_constant_distribution() -> None:
    labels = np.array([1, 1, 0, 0] * 4)
    scores = labels.astype(float)
    groups = np.repeat(np.arange(4), 4)
    report = cluster_bootstrap(labels, scores, groups, 0.5, [2], seed=42)
    assert report["pr_auc"]["value"] == 1.0
    assert report["pr_auc"]["ci95"] == [1.0, 1.0]
    with pytest.raises(ValueError, match="1,000"):
        cluster_bootstrap(labels, scores, groups, 0.5, [2], seed=42, resamples=999)


def test_paired_bootstrap_detects_difference_and_tie() -> None:
    labels = np.tile(np.array([1, 0, 0, 1]), 20)
    first = np.tile(np.array([0.1, 0.9, 0.8, 0.2]), 20)
    second = np.tile(np.array([0.9, 0.1, 0.2, 0.8]), 20)
    groups = np.repeat(np.arange(20), 4)
    metric = lambda y, score: float(metric_values(y, score, 0.5, [20])["pr_auc"] or 0)
    difference = paired_cluster_bootstrap(labels, first, second, groups, metric, seed=9)
    assert difference["ci95"][0] > 0
    tied = paired_cluster_bootstrap(labels, second, second, groups, metric, seed=9)
    assert tied["ci95"] == [0.0, 0.0]
    assert tied["interpretation"] == "no detectable difference"
    all_metrics = paired_cluster_bootstrap_all(
        labels, first, second, groups, 0.5, 0.5, [20], seed=9)
    assert all_metrics["pr_auc"] == difference
    assert all_metrics["precision_at_20"]["ci95"][0] > 0
    no_difference = paired_cluster_bootstrap_all(
        labels, second, second, groups, 0.5, 0.5, [20], seed=9)
    assert all(item["ci95"] == [0.0, 0.0] for item in no_difference.values())


def test_calibration_fixed_bins() -> None:
    rows = calibration_bins(np.array([0, 1, 1, 0]), np.array([0.0, 0.2, 0.9, 1.0]), 2)
    assert rows[0]["count"] == 2
    assert rows[0]["observed_fraction"] == 0.5
    assert rows[1]["count"] == 2
    assert rows[1]["mean_probability"] == 0.95


def test_tiny_harness_is_deterministic() -> None:
    wallets = ["wallet-a", "wallet-b", "wallet-c", "wallet-d"]
    labels = np.array([1, 0, 1, 0])
    scores = np.array([0.8, 0.2, 0.7, 0.1])
    groups = np.array(["a", "b", "c", "d"])
    first = cluster_bootstrap(labels, scores, groups, 0.5, [2], seed=42)
    second = cluster_bootstrap(labels, scores, groups, 0.5, [2], seed=42)
    assert first == second
    assert _hash_rankings(wallets, scores) == _hash_rankings(wallets, scores.copy())
    first_run = evaluate_one("normal", 41, 5_000, 1_000)
    second_run = evaluate_one("normal", 41, 5_000, 1_000)
    assert first_run["test_positive_count"] > 0
    assert first_run["ranking_hash"] == second_run["ranking_hash"]
    assert first_run["explanation_hash"] == second_run["explanation_hash"]
    assert first_run["tables"] == second_run["tables"]
    assert first_run["sparse"]["paired"] == second_run["sparse"]["paired"]
    assert first_run["label_shuffle"] == second_run["label_shuffle"]
    for table in (*first_run["tables"].values(),
                  *first_run["sparse"]["tables"].values()):
        assert table["data_source"] == "synthetic"
        assert isinstance(table["test_positive_count"], int)
        assert table["test_positive_count"] >= 0
        assert all("ci95" in metric for metric in table["metrics"].values())
    transfer = first_run["adversarial_transfer"]
    assert transfer["data_source"] == "synthetic"
    assert transfer["normal_test_positive_count"] == first_run["test_positive_count"]
    assert isinstance(transfer["adversarial_test_positive_count"], int)


def test_sparse_expansion_respects_low_sufficiency() -> None:
    features = pl.DataFrame({"wallet_address": ["one-wallet", "two-wallet"],
                             "last_seen": ["2025-01-01T00:00:00+00:00"] * 2,
                             "transaction_count": [1, 2],
                             "activity_duration_seconds": [0.0, 86400.0 * 10],
                             "network_observation_count": [1, 5]})
    edges = pl.DataFrame({"source": ["one-wallet"], "target": ["two-wallet"],
                          "confidence": [0.9], "evidence_type": ["direct"]})
    priorities = {"one-wallet": 50.0, "two-wallet": 90.0}
    scores, measured = _expansion_scores(edges, features, priorities,
                                          ["one-wallet", "two-wallet"])
    assert measured["sufficiency_skipped_wallet_count"] == 1
    assert scores[1] == 0.9


def test_label_shuffle_uses_only_training_and_validation_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, np.ndarray] = {}

    class Model:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def fit(self, _features: np.ndarray, labels: np.ndarray) -> None:
            captured["train"] = labels.copy()

        def predict_proba(self, features: np.ndarray) -> np.ndarray:
            positives = np.full(len(features), 0.5)
            return np.column_stack((1 - positives, positives))

    class Calibrator:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def fit(self, _scores: np.ndarray, labels: np.ndarray) -> None:
            captured["validation"] = labels.copy()

        def predict(self, scores: np.ndarray) -> np.ndarray:
            return scores

    monkeypatch.setattr(evaluation, "XGBClassifier", Model)
    monkeypatch.setattr(evaluation, "IsotonicRegression", Calibrator)
    features = pl.DataFrame({"wallet_address": ["a", "b", "c", "d", "e", "f"],
                             "signal": [0., 1., 2., 3., 4., 5.]})
    parts = {"train": features.head(3), "validation": features.slice(3, 2)}
    evaluation._alternative_probabilities(
        parts, features, {"a", "d", "f"}, ["signal"], 17, shuffled=True)
    generator = np.random.default_rng(17)
    assert np.array_equal(captured["train"], generator.permutation([1, 0, 0]))
    assert np.array_equal(captured["validation"], generator.permutation([1, 0]))
