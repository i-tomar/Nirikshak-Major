"""Held-out ranking metrics and cluster-resampled uncertainty estimates."""

from collections.abc import Callable
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score  # type: ignore[import-untyped]


def precision_recall_at_k(labels: np.ndarray, scores: np.ndarray, k: int) -> tuple[float, float | None]:
    """Rank descending by score with stable input order breaking ties."""
    if k < 1:
        raise ValueError("K must be positive")
    top = np.argsort(-scores, kind="stable")[: min(k, len(scores))]
    hits = int(np.asarray(labels)[top].sum())
    return hits / len(top) if len(top) else 0.0, hits / int(labels.sum()) if labels.sum() else None


def calibration_bins(labels: np.ndarray, probabilities: np.ndarray, bins: int = 10) -> list[dict[str, float | int | None]]:
    """Use fixed, validation-independent probability bins."""
    if bins < 1 or np.any((probabilities < 0) | (probabilities > 1)):
        raise ValueError("Invalid calibration input")
    indexes = np.minimum((probabilities * bins).astype(int), bins - 1)
    return [
        {"lower": i / bins, "upper": (i + 1) / bins, "count": int(mask.sum()),
         "mean_probability": float(probabilities[mask].mean()) if mask.any() else None,
         "observed_fraction": float(labels[mask].mean()) if mask.any() else None}
        for i in range(bins)
        for mask in [indexes == i]
    ]


def calibration_bins_with_ci(
    labels: np.ndarray, probabilities: np.ndarray, draw_indices: list[np.ndarray],
    bins: int = 10,
) -> list[dict[str, Any]]:
    """Estimate reliability-bin uncertainty from the same cluster draws."""
    if len(draw_indices) < 1000:
        raise ValueError("At least 1,000 resamples are required")
    labels = np.asarray(labels)
    probabilities = np.asarray(probabilities)
    result: list[dict[str, Any]] = calibration_bins(labels, probabilities, bins)
    assigned = np.minimum((probabilities * bins).astype(int), bins - 1)
    observed: list[list[float]] = [[] for _ in range(bins)]
    predicted: list[list[float]] = [[] for _ in range(bins)]
    for selected in draw_indices:
        counts = np.bincount(assigned[selected], minlength=bins)
        positive = np.bincount(assigned[selected], weights=labels[selected], minlength=bins)
        probability = np.bincount(assigned[selected], weights=probabilities[selected], minlength=bins)
        for i in range(bins):
            if counts[i]:
                observed[i].append(float(positive[i] / counts[i]))
                predicted[i].append(float(probability[i] / counts[i]))
    for i, row in enumerate(result):
        row["observed_fraction_ci95"] = ([float(np.quantile(observed[i], 0.025)),
                                          float(np.quantile(observed[i], 0.975))]
                                         if observed[i] else None)
        row["mean_probability_ci95"] = ([float(np.quantile(predicted[i], 0.025)),
                                         float(np.quantile(predicted[i], 0.975))]
                                        if predicted[i] else None)
    return result


def metric_values(labels: np.ndarray, scores: np.ndarray, threshold: float, ks: list[int]) -> dict[str, float | None]:
    """Calculate metrics on a fixed holdout, never selecting its threshold."""
    labels = np.asarray(labels, dtype=int)
    scores = np.asarray(scores, dtype=float)
    if len(labels) != len(scores) or not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("Invalid metric arrays")
    predicted = scores >= threshold
    tp = int(np.sum(predicted & (labels == 1)))
    fp = int(np.sum(predicted & (labels == 0)))
    fn = int(np.sum(~predicted & (labels == 1)))
    tn = int(np.sum(~predicted & (labels == 0)))
    both = labels.min() == 0 and labels.max() == 1 if len(labels) else False
    result: dict[str, float | None] = {
        "pr_auc": float(average_precision_score(labels, scores)) if both else None,
        "roc_auc": float(roc_auc_score(labels, scores)) if both else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0,
        "false_positive_rate": fp / (fp + tn) if (fp + tn) else None,
        "brier_score": float(brier_score_loss(labels, scores)) if len(labels) else None,
    }
    order = np.argsort(-scores, kind="stable")
    ranked_positives = np.cumsum(labels[order])
    positives = int(labels.sum())
    for k in ks:
        if k < 1:
            raise ValueError("K must be positive")
        selected = min(k, len(labels))
        hits = int(ranked_positives[selected - 1]) if selected else 0
        result[f"precision_at_{k}"] = hits / selected if selected else 0.0
        result[f"recall_at_{k}"] = hits / positives if positives else None
    return result


def choose_threshold(labels: np.ndarray, scores: np.ndarray) -> float:
    """Choose F1 operating point using validation labels only."""
    if not len(scores):
        return 1.0
    order = np.argsort(-scores, kind="stable")
    ranked_scores = np.asarray(scores)[order]
    ranked_labels = np.asarray(labels, dtype=int)[order]
    group_ends = np.r_[np.flatnonzero(np.diff(ranked_scores) != 0), len(scores) - 1]
    true_positives = np.cumsum(ranked_labels)[group_ends]
    selected = group_ends + 1
    denominators = selected + int(ranked_labels.sum())
    f1 = np.divide(2 * true_positives, denominators,
                   out=np.zeros(len(group_ends), dtype=float), where=denominators != 0)
    best = float(f1.max())
    if best == 0.0:
        return float(max(1.0, ranked_scores[0]))
    # Scores are descending: the first maximum is the highest tied threshold.
    return float(ranked_scores[group_ends[int(np.flatnonzero(f1 == best)[0])]])


def cluster_bootstrap(
    labels: np.ndarray, scores: np.ndarray, groups: np.ndarray, threshold: float,
    ks: list[int], *, seed: int, resamples: int = 1000,
    draw_indices: list[np.ndarray] | None = None,
) -> dict[str, dict[str, float | list[float] | None]]:
    """Resample complete entity groups, retaining original row order within each draw."""
    if resamples < 1000:
        raise ValueError("At least 1,000 resamples are required")
    labels, scores, groups = np.asarray(labels), np.asarray(scores), np.asarray(groups)
    if draw_indices is None:
        draw_indices = cluster_resample_indices(groups, seed=seed, resamples=resamples)
    elif len(draw_indices) != resamples:
        raise ValueError("Bootstrap draw count mismatch")
    point = metric_values(labels, scores, threshold, ks)
    draws: dict[str, list[float]] = {name: [] for name in point}
    for selected in draw_indices:
        sample = metric_values(labels[selected], scores[selected], threshold, ks)
        for name, value in sample.items():
            if value is not None:
                draws[name].append(value)
    return {name: {"value": value,
                   "ci95": [float(np.quantile(draws[name], 0.025)),
                            float(np.quantile(draws[name], 0.975))] if draws[name] else None}
            for name, value in point.items()}


def cluster_resample_indices(groups: np.ndarray, *, seed: int,
                             resamples: int = 1000) -> list[np.ndarray]:
    """Generate one reusable set of fixed-seed complete-group bootstrap draws."""
    if resamples < 1000:
        raise ValueError("At least 1,000 resamples are required")
    unique, inverse = np.unique(groups, return_inverse=True)
    members = [np.flatnonzero(inverse == i) for i in range(len(unique))]
    rng = np.random.default_rng(seed)
    return [np.concatenate([members[i] for i in rng.integers(0, len(members), len(members))])
            for _ in range(resamples)]


def paired_cluster_bootstrap(
    labels: np.ndarray, first: np.ndarray, second: np.ndarray, groups: np.ndarray,
    metric: Callable[[np.ndarray, np.ndarray], float], *, seed: int,
    resamples: int = 1000,
    second_metric: Callable[[np.ndarray, np.ndarray], float] | None = None,
    draw_indices: list[np.ndarray] | None = None,
) -> dict[str, Any]:
    """Resample the same groups for both fixed rankings and estimate second minus first."""
    if resamples < 1000:
        raise ValueError("At least 1,000 resamples are required")
    if draw_indices is None:
        draw_indices = cluster_resample_indices(groups, seed=seed, resamples=resamples)
    elif len(draw_indices) != resamples:
        raise ValueError("Bootstrap draw count mismatch")
    differences = []
    second_metric = metric if second_metric is None else second_metric
    for idx in draw_indices:
        differences.append(second_metric(labels[idx], second[idx]) - metric(labels[idx], first[idx]))
    interval = [float(np.quantile(differences, 0.025)), float(np.quantile(differences, 0.975))]
    return {"difference": second_metric(labels, second) - metric(labels, first), "ci95": interval,
            "interpretation": "no detectable difference" if interval[0] <= 0 <= interval[1]
            else "difference detected"}


def paired_cluster_bootstrap_all(
    labels: np.ndarray, first: np.ndarray, second: np.ndarray, groups: np.ndarray,
    first_threshold: float, second_threshold: float, ks: list[int], *, seed: int,
    resamples: int = 1000, draw_indices: list[np.ndarray] | None = None,
) -> dict[str, dict[str, Any]]:
    """Estimate all paired metric differences from each shared cluster draw once."""
    if resamples < 1000:
        raise ValueError("At least 1,000 resamples are required")
    if draw_indices is None:
        draw_indices = cluster_resample_indices(groups, seed=seed, resamples=resamples)
    elif len(draw_indices) != resamples:
        raise ValueError("Bootstrap draw count mismatch")
    point_first = metric_values(labels, first, first_threshold, ks)
    point_second = metric_values(labels, second, second_threshold, ks)
    draws: dict[str, list[float]] = {name: [] for name in point_first}
    for indices in draw_indices:
        sample_labels = labels[indices]
        left = metric_values(sample_labels, first[indices], first_threshold, ks)
        right = metric_values(sample_labels, second[indices], second_threshold, ks)
        for name, values in draws.items():
            values.append(float(right[name] or 0.0) - float(left[name] or 0.0))
    result: dict[str, dict[str, Any]] = {}
    for name, values in draws.items():
        interval = [float(np.quantile(values, 0.025)),
                    float(np.quantile(values, 0.975))]
        result[name] = {
            "difference": float(point_second[name] or 0.0) - float(point_first[name] or 0.0),
            "ci95": interval,
            "interpretation": "no detectable difference" if interval[0] <= 0 <= interval[1]
            else "difference detected",
        }
    return result


def independent_cluster_difference(
    first_labels: np.ndarray, first_scores: np.ndarray, first_groups: np.ndarray,
    second_labels: np.ndarray, second_scores: np.ndarray, second_groups: np.ndarray,
    threshold: float, ks: list[int], *, seed: int, resamples: int = 1000,
) -> dict[str, dict[str, float | list[float] | None]]:
    """Bootstrap differences between two independent cluster-grouped holdouts."""
    if resamples < 1000:
        raise ValueError("At least 1,000 resamples are required")
    def members(groups: np.ndarray) -> list[np.ndarray]:
        _, inverse = np.unique(groups, return_inverse=True)
        return [np.flatnonzero(inverse == i) for i in range(int(inverse.max()) + 1)]

    first_members, second_members = members(first_groups), members(second_groups)
    rng = np.random.default_rng(seed)
    original_first = metric_values(first_labels, first_scores, threshold, ks)
    original_second = metric_values(second_labels, second_scores, threshold, ks)
    draws: dict[str, list[float]] = {name: [] for name in original_first}
    for _ in range(resamples):
        first_idx = np.concatenate([first_members[i] for i in rng.integers(0, len(first_members), len(first_members))])
        second_idx = np.concatenate([second_members[i] for i in rng.integers(0, len(second_members), len(second_members))])
        first = metric_values(first_labels[first_idx], first_scores[first_idx], threshold, ks)
        second = metric_values(second_labels[second_idx], second_scores[second_idx], threshold, ks)
        for name, values in draws.items():
            left, right = first[name], second[name]
            if left is not None and right is not None:
                values.append(right - left)
    result: dict[str, dict[str, float | list[float] | None]] = {}
    for name, values in draws.items():
        left, right = original_first[name], original_second[name]
        result[name] = {"value": right - left if left is not None and right is not None else None,
                        "ci95": [float(np.quantile(values, 0.025)),
                                 float(np.quantile(values, 0.975))] if values else None}
    return result
