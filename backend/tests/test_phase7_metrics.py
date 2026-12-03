"""Known-answer checks for the Phase 7 evaluation primitives."""

import numpy as np
import pytest
from app.ml.evaluation_metrics import (
    calibration_bins,
    cluster_bootstrap,
    metric_values,
    paired_cluster_bootstrap,
    precision_recall_at_k,
)
from scripts.evaluate import _hash_rankings


def test_precision_recall_known_ranking() -> None:
    labels = np.array([1, 0, 1, 0])
    scores = np.array([0.9, 0.8, 0.7, 0.6])
    assert precision_recall_at_k(labels, scores, 2) == (0.5, 0.5)
    assert precision_recall_at_k(labels, scores, 3) == (2 / 3, 1.0)
    assert metric_values(labels, scores, 0.75, [2])["false_positive_rate"] == 0.5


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
