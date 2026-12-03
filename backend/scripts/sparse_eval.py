"""Backend-only, time-aware sparse-wallet evaluation hook for Phase 7."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import numpy as np
import polars as pl
from app.ml.anomaly import AnomalyModel
from app.ml.clustering import build_entity_clusters
from app.ml.features import NUMERICAL_FEATURE_NAMES, extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.propagation import propagate_risk, typed_wallet_edges
from app.ml.risk import rank_leads, score_priority
from app.ml.sparse import expand_evidence, sparse_config
from app.ml.supervised import (
    attach_feature_time,
    chronological_group_split,
    load_supervised,
    score_supervised,
    train_supervised,
)
from app.pipeline.loader import load_transactions
from app.pipeline.normalizer import normalize_dataset
from app.pipeline.storage import get_parquet_paths, save_normalized_tables
from scripts.generate_dataset import SyntheticBitcoinGenerator, export_dataset


def precision_recall_at_k(
    scores: dict[str, float], test_wallets: set[str], positives: set[str], k: int,
) -> dict[str, float | int | None]:
    """Compute only after scores and the chronological holdout are fixed."""
    ordered = sorted(test_wallets, key=lambda wallet: (-scores[wallet], wallet))[:k]
    hits = len(set(ordered) & positives)
    support = len(test_wallets & positives)
    return {"precision_at_k": hits / len(ordered) if ordered else 0.0,
            "recall_at_k": hits / support if support else None,
            "k": len(ordered), "test_positive_count": support,
            "test_sparse_wallet_count": len(test_wallets)}


def evaluate_sparse(output: Path, *, n_tx: int = 5_000, seed: int = 42) -> dict[str, object]:
    """Generate an isolated sparse profile, train earlier groups and score later ones."""
    with TemporaryDirectory(dir=BACKEND / "data") as temporary:
        root = Path(temporary)
        generator = SyntheticBitcoinGenerator(
            num_tx=n_tx, num_wallets=1200, num_ips=350, anomaly_pct=5.0,
            days=7, start_time=datetime(2025, 1, 1, 16, 40, tzinfo=UTC),
            seed=seed, profile="sparse",
        )
        transactions, labels = generator.generate()
        csv, _, truth_path = export_dataset(transactions, labels, root, output_format="csv")
        records, rejected = load_transactions(csv)
        if rejected or len(records) != n_tx:
            raise ValueError("Sparse fixture ingestion failed")
        normalized_dir = root / "normalized"
        save_normalized_tables(normalize_dataset(records), normalized_dir)
        paths = get_parquet_paths(normalized_dir)
        patterns = detect_patterns(normalized_dir)
        assignments, profiles = build_entity_clusters(normalized_dir, patterns)
        features = extract_wallet_features(normalized_dir, assignments, profiles,
                                           pattern_membership(patterns))
        split = chronological_group_split(attach_feature_time(features, paths["transactions"]),
                                          train_fraction=0.4, validation_fraction=0.2)
        training = split.filter(pl.col("split") == "train")
        test = split.filter((pl.col("split") == "test") &
                            (pl.col("transaction_count") <= 2))
        if test.is_empty():
            raise ValueError("Sparse profile has no test wallets")
        model_dir = root / "models"
        train_supervised(features, truth_path, paths["transactions"], model_dir, seed=seed,
                         train_fraction=0.4, validation_fraction=0.2)
        model = load_supervised(model_dir)
        seeds = set(model["training_seeds"])
        if not seeds <= set(training["wallet_address"].to_list()):
            raise AssertionError("Propagation seed escaped the training slice")
        forest = AnomalyModel()
        train_matrix = training.select(NUMERICAL_FEATURE_NAMES).to_numpy()
        all_matrix = features.select(NUMERICAL_FEATURE_NAMES).to_numpy()
        forest.model.fit(train_matrix)
        train_raw = -forest.model.score_samples(train_matrix)
        all_raw = -forest.model.score_samples(all_matrix)
        sorted_raw = np.sort(train_raw)
        percentiles = 100 * np.searchsorted(sorted_raw, all_raw, side="right") / len(sorted_raw)
        center = np.median(train_matrix, axis=0)
        spread = np.median(np.abs(train_matrix - center), axis=0)
        spread = np.where(spread > 0, spread, 1.0)
        robust_train = np.median(np.abs(train_matrix - center) / spread, axis=1)
        robust_all = np.median(np.abs(all_matrix - center) / spread, axis=1)
        robust_pct = np.searchsorted(np.sort(robust_train), robust_all, side="right") / len(robust_train)
        agreement = ((forest.model.predict(all_matrix) == -1) ==
                     (robust_pct >= 0.95)).astype(float)
        anomalies = features.select("wallet_address").with_columns(
            pl.Series("anomaly_score", all_raw),
            pl.Series("anomaly_percentile", percentiles),
            pl.Series("detector_agreement", agreement),
        )
        edges = typed_wallet_edges(normalized_dir)
        propagation = propagate_risk(features.select("wallet_address"), edges, seeds)
        probabilities = score_supervised(features, model_dir, paths["transactions"])
        full = score_priority(rank_leads(features, anomalies), probabilities, propagation)
        baseline_scores = dict(zip(features["wallet_address"].to_list(), all_raw))
        full_scores = dict(full.select("wallet_address", "priority_score").iter_rows())
        decorated = (edges
            .join(features.select(pl.col("wallet_address").alias("source"),
                                  pl.col("last_seen").alias("source_last_seen")),
                  on="source", how="left")
            .join(features.select(pl.col("wallet_address").alias("target"),
                                  pl.col("last_seen").alias("target_last_seen")),
                  on="target", how="left")
            .with_columns(pl.max_horizontal("source_last_seen", "target_last_seen")
                          .alias("timestamp"),
                          (pl.col("evidence_type") != "direct")
                          .alias("shared_infrastructure"))
            .sort(["source", "target", "evidence_type", "confidence"],
                  descending=[False, False, False, True])
            .with_row_index("edge_index")
            .with_columns(pl.concat_str(pl.lit("edge:"),
                          pl.col("edge_index").cast(pl.String)).alias("evidence_id"))
            .drop("edge_index", "source_last_seen", "target_last_seen"))
        adjacency: dict[str, list[dict[str, object]]] = {}
        for edge in decorated.iter_rows(named=True):
            for address in (str(edge["source"]), str(edge["target"])):
                adjacency.setdefault(address, []).append(edge)
        expanded_scores = dict(full_scores)
        settings = sparse_config()
        test_wallets = set(test["wallet_address"].to_list())
        last_seen = dict(features.select("wallet_address", "last_seen").iter_rows())
        for wallet in sorted(test_wallets):
            first = adjacency.get(wallet, [])
            neighbors = {str(edge["source"]) for edge in first} | {
                str(edge["target"]) for edge in first}
            candidate = list(first) + [edge for address in neighbors
                if len(adjacency.get(address, [])) <= settings["hub_degree_cap"]
                for edge in adjacency.get(address, [])]
            result = expand_evidence(wallet, candidate, full_scores, full_scores[wallet],
                                     config=settings,
                                     reference_time=datetime.fromisoformat(str(last_seen[wallet])))
            expanded_scores[wallet] = result["priority_after"]
        # Evaluation labels are consulted only after all model scores are fixed.
        positives = {wallet for wallet, record in labels["wallets"].items()
                     if record.get("label") == "suspicious"}
        k = min(100, len(test_wallets))
        report: dict[str, object] = {
            "data_source": "synthetic", "profile": "sparse", "seed": seed,
            "split": "chronological_cluster_grouped_40_20_40", "train_wallets": len(training),
            "test_sparse_wallets": len(test_wallets), "training_seed_count": len(seeds),
            "behavior_only": precision_recall_at_k(baseline_scores, test_wallets, positives, k),
            "full_without_expansion": precision_recall_at_k(full_scores, test_wallets, positives, k),
            "full_with_expansion": precision_recall_at_k(expanded_scores, test_wallets, positives, k),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, sort_keys=True, indent=2), encoding="utf-8")
        return report


if __name__ == "__main__":
    print(json.dumps(evaluate_sparse(BACKEND / "data" / "analysis" / "sparse_eval.json"),
                     sort_keys=True))
