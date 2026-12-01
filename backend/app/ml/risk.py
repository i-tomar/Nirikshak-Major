"""Rank investigative leads using empirical percentiles."""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl
from scipy.stats import rankdata  # type: ignore[import-untyped]  # SciPy stubs are not pinned.


@dataclass(frozen=True)
class RiskWeights:
    anomaly: float = 0.55
    activity: float = 0.20
    network: float = 0.10
    behavior: float = 0.15


@dataclass(frozen=True)
class RiskThresholds:
    critical: float = 90
    high: float = 75
    medium: float = 50


def rank_leads(features: pl.DataFrame, anomalies: pl.DataFrame) -> pl.DataFrame:
    """Calculate relative priorities, with wallet address as the final tie breaker."""
    rows = features.join(anomalies, on="wallet_address")
    weights = RiskWeights()
    thresholds = RiskThresholds()
    signals = {
        "activity": "transaction_count",
        "network": "unique_ip_count",
        "behavior": "amount_fragmentation_score",
    }
    scores = {"anomaly": rows["anomaly_percentile"].to_numpy()}
    for group, feature in signals.items():
        scores[group] = 100 * (rankdata(rows[feature]) - 0.5) / len(rows)
    priority = sum(scores[group] * getattr(weights, group) for group in scores)
    tiers = np.select(
        [
            priority >= thresholds.critical,
            priority >= thresholds.high,
            priority >= thresholds.medium,
        ],
        ["CRITICAL", "HIGH", "MEDIUM"],
        default="LOW",
    )
    return rows.with_columns(
        pl.Series("risk_score", np.round(priority, 2)),
        pl.Series("risk_level", tiers),
        *[pl.Series(f"sub_{group}_score", values) for group, values in scores.items()],
    ).sort(
        ["risk_score", "anomaly_score", "wallet_address"],
        descending=[True, True, False],
    )


SCORE_CONFIG = Path(__file__).resolve().parents[2] / "config" / "risk_weights.json"


def scoring_weights(path: Path = SCORE_CONFIG) -> dict[str, float]:
    """Validate priority and confidence blends independently."""
    weights = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        "supervised",
        "anomaly",
        "patterns",
        "propagation",
        "agreement",
        "evidence",
    }
    if set(weights) != expected or any(
        type(value) not in (int, float) or value < 0 or value > 1
        for value in weights.values()
    ):
        raise ValueError("Invalid scoring weights")
    if (
        abs(
            sum(
                weights[name]
                for name in ("supervised", "anomaly", "patterns", "propagation")
            )
            - 1
        )
        > 1e-9
    ):
        raise ValueError("Priority weights must sum to one")
    if abs(weights["agreement"] + weights["evidence"] - 1) > 1e-9:
        raise ValueError("Confidence weights must sum to one")
    return weights


def score_priority(
    legacy_leads: pl.DataFrame,
    probabilities: pl.DataFrame | None = None,
    propagation: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Add calibrated priority and separate evidence confidence to legacy leads."""
    weights = scoring_weights()
    rows = legacy_leads.with_columns(pl.col("risk_score").alias("legacy_risk_score"))
    if probabilities is not None:
        rows = rows.join(
            probabilities.select("wallet_address", "supervised_probability"),
            on="wallet_address",
            how="left",
        )
    else:
        rows = rows.with_columns(
            pl.lit(None, dtype=pl.Float64).alias("supervised_probability")
        )
    if propagation is not None:
        rows = rows.join(
            propagation.select(
                "wallet_address",
                "propagated_risk",
                "min_hops_to_seed",
                "contributing_path",
            ),
            on="wallet_address",
            how="left",
        )
    else:
        rows = rows.with_columns(
            pl.lit(0.0).alias("propagated_risk"),
            pl.lit(None, dtype=pl.Int64).alias("min_hops_to_seed"),
            pl.lit(None, dtype=pl.List(pl.String)).alias("contributing_path"),
        )
    pattern_columns = [
        name
        for name in rows.columns
        if name.startswith("pattern_") and name != "pattern_name"
    ]
    pattern_value = (
        pl.max_horizontal(*[pl.col(name).cast(pl.Float64) for name in pattern_columns])
        if pattern_columns
        else pl.lit(0.0)
    )
    available = pl.col("supervised_probability").is_not_null()
    numerator = (
        pl.col("supervised_probability").fill_null(0.0) * weights["supervised"]
        + pl.col("anomaly_percentile") / 100 * weights["anomaly"]
        + pattern_value.clip(0, 1) * weights["patterns"]
        + pl.col("propagated_risk").fill_null(0.0) * weights["propagation"]
    )
    denominator = pl.when(available).then(1.0).otherwise(1 - weights["supervised"])
    thresholds = RiskThresholds()
    return rows.with_columns(
        (100 * numerator / denominator).clip(0, 100).round(2).alias("priority_score"),
        (
            pl.col("detector_agreement").fill_null(0.0) * weights["agreement"]
            + (pl.col("transaction_count") / (pl.col("transaction_count") + 5)).clip(
                0, 1
            )
            * weights["evidence"]
        )
        .clip(0, 1)
        .round(3)
        .alias("confidence"),
    ).with_columns(
        pl.when(pl.col("priority_score") >= thresholds.critical)
        .then(pl.lit("CRITICAL"))
        .when(pl.col("priority_score") >= thresholds.high)
        .then(pl.lit("HIGH"))
        .when(pl.col("priority_score") >= thresholds.medium)
        .then(pl.lit("MEDIUM"))
        .otherwise(pl.lit("LOW"))
        .alias("priority_tier"),
        pl.lit("3b-1").alias("model_version"),
    )
