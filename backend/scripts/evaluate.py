"""Reproducible, offline synthetic holdout evaluation for wallet leads."""

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import numpy as np
import polars as pl
from app.ml.anomaly import AnomalyModel, IsolationForestConfig
from app.ml.clustering import build_entity_clusters
from app.ml.evaluation_metrics import (
    calibration_bins_with_ci,
    choose_threshold,
    cluster_bootstrap,
    cluster_resample_indices,
    independent_cluster_difference,
    paired_cluster_bootstrap_all,
)
from app.ml.explain import explain_top_k
from app.ml.features import NUMERICAL_FEATURE_NAMES, extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.propagation import propagate_risk, typed_wallet_edges
from app.ml.risk import rank_leads, score_priority
from app.ml.sparse import counterfactual_check, expand_evidence, sparse_config
from app.ml.sufficiency import compute_sufficiency
from app.ml.supervised import (
    FEATURES,
    attach_feature_time,
    chronological_group_split,
    load_supervised,
    score_supervised,
    train_supervised,
    training_labels,
)
from app.pipeline.loader import load_transactions
from app.pipeline.normalizer import normalize_dataset
from app.pipeline.storage import get_parquet_paths, save_normalized_tables
from scripts.generate_dataset import SyntheticBitcoinGenerator, export_dataset
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from xgboost import XGBClassifier

PROFILE_NAMES = ("normal", "sparse", "adversarial")
DEFAULT_SEEDS = (41, 42, 43, 44, 45)
REPORT = BACKEND / "data" / "analysis" / "evaluation_report.json"
NETWORK_FEATURES = {"unique_ip_count", "unique_asn_count", "unique_country_count",
                    "network_observation_count", "linked_ip_count", "direct_link_count"}


def _hash_rankings(wallets: list[str], scores: np.ndarray) -> str:
    ordered = sorted(zip(wallets, scores.tolist()), key=lambda row: (-row[1], row[0]))
    return sha256(json.dumps(ordered, separators=(",", ":")).encode()).hexdigest()


def _wallet_scores(table: pl.DataFrame, column: str, wallets: list[str]) -> np.ndarray:
    values = dict(table.select("wallet_address", column).iter_rows())
    return np.asarray([float(values[wallet]) for wallet in wallets])


def _alternative_probabilities(
    parts: dict[str, pl.DataFrame], features: pl.DataFrame, positives: set[str],
    names: list[str], seed: int, *, shuffled: bool = False,
) -> pl.DataFrame:
    """Fit an ablation or shuffled control with the same fixed recipe and split."""
    train = parts["train"]
    validation = parts["validation"]
    y_train = np.asarray([int(wallet in positives) for wallet in train["wallet_address"]])
    y_validation = np.asarray([int(wallet in positives) for wallet in validation["wallet_address"]])
    if shuffled:
        rng = np.random.default_rng(seed)
        y_train = rng.permutation(y_train)
        y_validation = rng.permutation(y_validation)
    model = XGBClassifier(n_estimators=120, max_depth=3, learning_rate=0.05,
                          subsample=1.0, colsample_bytree=1.0, n_jobs=1,
                          random_state=seed,
                          scale_pos_weight=int((y_train == 0).sum()) / int(y_train.sum()),
                          eval_metric="logloss")
    model.fit(train.select(names).to_numpy(), y_train)
    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit(model.predict_proba(validation.select(names).to_numpy())[:, 1],
                   y_validation)
    return features.select("wallet_address").with_columns(
        pl.Series("supervised_probability",
                  calibrator.predict(model.predict_proba(features.select(names).to_numpy())[:, 1])))


def _expansion_scores(
    edges: pl.DataFrame, features: pl.DataFrame, scores: dict[str, float],
    wallets: list[str], *, enforce_sufficiency: bool = True,
) -> tuple[np.ndarray, dict[str, float | int]]:
    """Bound candidate edges per selected wallet and measure observed work."""
    decorated = (edges
        .join(features.select(pl.col("wallet_address").alias("source"),
                              pl.col("last_seen").alias("source_last_seen")),
              on="source", how="left")
        .join(features.select(pl.col("wallet_address").alias("target"),
                              pl.col("last_seen").alias("target_last_seen")),
              on="target", how="left")
        .with_columns(pl.max_horizontal("source_last_seen", "target_last_seen")
                      .alias("timestamp"),
                      (pl.col("evidence_type") != "direct").alias("shared_infrastructure"))
        .sort(["source", "target", "evidence_type", "confidence"],
              descending=[False, False, False, True])
        .with_row_index("edge_index")
        .with_columns(pl.concat_str(pl.lit("edge:"), pl.col("edge_index").cast(pl.String))
                      .alias("evidence_id"))
        .drop("edge_index", "source_last_seen", "target_last_seen"))
    adjacency: dict[str, list[dict[str, Any]]] = {}
    for edge in decorated.iter_rows(named=True):
        for address in (str(edge["source"]), str(edge["target"])):
            adjacency.setdefault(address, []).append(edge)
    last_seen = dict(features.select("wallet_address", "last_seen").iter_rows())
    sufficiency_rows = {str(row["wallet_address"]): row for row in features.select(
        "wallet_address", "transaction_count", "activity_duration_seconds",
        "network_observation_count").iter_rows(named=True)}
    output = []
    inspected = useful = naive = removals = fragile = skipped = 0
    naive_min: int | None = None
    naive_max = 0
    start = perf_counter()
    settings = sparse_config()
    for wallet in wallets:
        row = sufficiency_rows[wallet]
        sufficiency = compute_sufficiency(
            int(row["transaction_count"]),
            float(row["activity_duration_seconds"] or 0) / 86400,
            1.0, int(row["network_observation_count"] or 0), 2)
        if enforce_sufficiency and sufficiency.label != "LOW":
            skipped += 1
            output.append(scores[wallet] / 100)
            continue
        first = adjacency.get(wallet, [])
        neighbors = {str(edge["source"]) for edge in first} | {
            str(edge["target"]) for edge in first}
        full_two_hop = set(neighbors)
        for address in neighbors:
            full_two_hop.update(str(edge["source"]) for edge in adjacency.get(address, []))
            full_two_hop.update(str(edge["target"]) for edge in adjacency.get(address, []))
        full_two_hop.discard(wallet)
        naive += len(full_two_hop)
        naive_min = len(full_two_hop) if naive_min is None else min(naive_min, len(full_two_hop))
        naive_max = max(naive_max, len(full_two_hop))
        candidate = first + [edge for address in neighbors
                             if len(adjacency.get(address, [])) <= settings["hub_degree_cap"]
                             for edge in adjacency.get(address, [])]
        result = expand_evidence(wallet, candidate, scores, scores[wallet],
                                 config=settings,
                                 reference_time=datetime.fromisoformat(str(last_seen[wallet])))
        checked = counterfactual_check(scores[wallet], result["added_neighbors"],
                                       top_k=settings["counterfactual_top_k"],
                                       fragile_drop_fraction=settings["fragile_drop_fraction"],
                                       context_cap=settings["priority_context_cap"])
        removals += len(checked["removals"])
        fragile += int(bool(checked["fragile"]))
        output.append(float(result["priority_after"]) / 100)
        inspected += int(result["nodes_inspected"])
        useful += int(result["useful_evidence_items_found"])
    return np.asarray(output), {"wallet_count": len(wallets), "nodes_inspected": inspected,
                                "useful_evidence_items_found": useful,
                                "counterfactual_removals": removals,
                                "fragile_wallet_count": fragile,
                                "sufficiency_skipped_wallet_count": skipped,
                                "naive_two_hop_nodes": naive,
                                "minimum_naive_two_hop_nodes": naive_min or 0,
                                "maximum_naive_two_hop_nodes": naive_max,
                                "efficiency": useful / inspected if inspected else 0.0,
                                "seconds_per_wallet": (perf_counter() - start) / len(wallets)
                                if wallets else 0.0}


def _dense_wallets(edges: pl.DataFrame, *, minimum: int = 200,
                   limit: int = 20) -> list[str]:
    """Select measured high-connectivity two-hop neighborhoods without labels."""
    adjacency: dict[str, set[str]] = {}
    for source, target in edges.select("source", "target").iter_rows():
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set()).add(source)
    selected = []
    for wallet in sorted(adjacency, key=lambda name: (-len(adjacency[name]), name))[:200]:
        reach = set(adjacency[wallet])
        for neighbor in adjacency[wallet]:
            reach.update(adjacency.get(neighbor, set()))
        reach.discard(wallet)
        if len(reach) >= minimum:
            selected.append(wallet)
        if len(selected) == limit:
            break
    return selected


def _adversarial_transfer(
    root: Path, seed: int, n_tx: int, model: dict[str, Any],
    forest: AnomalyModel, raw_train: np.ndarray, normal_labels: np.ndarray,
    normal_scores: np.ndarray, normal_groups: np.ndarray, normal_threshold: float,
    training_seeds: set[str], resamples: int,
) -> dict[str, Any]:
    """Apply the frozen normal model to the adversarial profile's later groups."""
    adversarial_root = root / "adversarial_transfer"
    adversarial_root.mkdir()
    generator = SyntheticBitcoinGenerator(num_tx=n_tx, num_wallets=max(1200, n_tx // 4),
        num_ips=350, anomaly_pct=5.0, days=7,
        start_time=datetime(2025, 1, 1, 16, 40, tzinfo=UTC), seed=seed,
        profile="adversarial")
    transactions, truth = generator.generate()
    csv, _, truth_path = export_dataset(transactions, truth, adversarial_root,
                                        output_format="csv")
    records, rejected = load_transactions(csv)
    if rejected or len(records) != n_tx:
        raise ValueError("Adversarial transfer ingestion failed")
    normalized = adversarial_root / "normalized"
    save_normalized_tables(normalize_dataset(records), normalized)
    paths = get_parquet_paths(normalized)
    patterns = detect_patterns(normalized)
    assignments, profiles = build_entity_clusters(normalized, patterns)
    features = extract_wallet_features(normalized, assignments, profiles,
                                       pattern_membership(patterns)).sort("wallet_address")
    split = chronological_group_split(attach_feature_time(features, paths["transactions"]))
    test = split.filter(pl.col("split") == "test").sort("wallet_address")
    matrix = features.select(NUMERICAL_FEATURE_NAMES).to_numpy()
    raw = -forest.model.score_samples(matrix)
    percentiles = np.searchsorted(np.sort(raw_train), raw, side="right") / len(raw_train)
    anomalies = features.select("wallet_address").with_columns(
        pl.Series("anomaly_score", raw), pl.Series("anomaly_percentile", 100 * percentiles),
        pl.Series("detector_agreement", np.ones(len(features))))
    probabilities = features.select("wallet_address").with_columns(
        pl.Series("supervised_probability", model["calibration"].predict(
            model["model"].predict_proba(features.select(FEATURES).to_numpy())[:, 1])))
    edges = typed_wallet_edges(normalized)
    propagated = propagate_risk(features.select("wallet_address"), edges, training_seeds)
    full = score_priority(rank_leads(features, anomalies), probabilities, propagated)
    scores = _wallet_scores(full, "priority_score", test["wallet_address"].to_list()) / 100
    # All scores are fixed before the independent adversarial truth is consulted.
    positives = training_labels(truth_path)
    labels = np.asarray([int(wallet in positives) for wallet in test["wallet_address"]])
    ks = [20, 40, max(1, int(normal_labels.sum()))]
    normal_metrics = cluster_bootstrap(normal_labels, normal_scores, normal_groups,
                                       normal_threshold, ks, seed=seed + 300,
                                       resamples=resamples)
    adversarial_metrics = cluster_bootstrap(labels, scores,
        test["entity_cluster_id"].to_numpy(), normal_threshold, ks,
        seed=seed + 301, resamples=resamples)
    difference = independent_cluster_difference(
        normal_labels, normal_scores, normal_groups,
        labels, scores, test["entity_cluster_id"].to_numpy(), normal_threshold,
        ks, seed=seed + 302, resamples=resamples)
    return {"data_source": "synthetic", "normal_test_positive_count": int(normal_labels.sum()),
            "normal_test_wallet_count": len(normal_labels),
            "adversarial_test_positive_count": int(labels.sum()),
            "adversarial_test_wallet_count": len(labels), "normal_metrics": normal_metrics,
            "adversarial_metrics": adversarial_metrics, "adversarial_minus_normal": difference,
            "model_trained_on": "normal_early_groups_only",
            "threshold_from": "normal_validation_only"}


def evaluate_one(profile: str, seed: int, n_tx: int, resamples: int) -> dict[str, Any]:
    """Fit on earlier complete groups and evaluate labels only after scores are fixed."""
    with TemporaryDirectory(dir=BACKEND / "data") as temporary:
        root = Path(temporary)
        generated = SyntheticBitcoinGenerator(num_tx=n_tx, num_wallets=max(1200, n_tx // 4),
                                              num_ips=350, anomaly_pct=5.0, days=7,
                                              start_time=datetime(2025, 1, 1, 16, 40, tzinfo=UTC),
                                              seed=seed, profile=profile)
        transactions, truth = generated.generate()
        csv, _, truth_path = export_dataset(transactions, truth, root, output_format="csv")
        records, rejected = load_transactions(csv)
        if rejected or len(records) != n_tx:
            raise ValueError("Synthetic ingestion did not preserve all transactions")
        normalized = root / "normalized"
        save_normalized_tables(normalize_dataset(records), normalized)
        paths = get_parquet_paths(normalized)
        patterns = detect_patterns(normalized)
        assignments, profiles = build_entity_clusters(normalized, patterns)
        features = extract_wallet_features(normalized, assignments, profiles,
                                           pattern_membership(patterns)).sort("wallet_address")
        train_fraction = 0.4 if profile == "sparse" else 0.6
        split = chronological_group_split(attach_feature_time(features, paths["transactions"]),
                                          train_fraction=train_fraction, validation_fraction=0.2)
        parts = {name: split.filter(pl.col("split") == name).sort("wallet_address")
                 for name in ("train", "validation", "test")}
        model_dir = root / "models"
        card = train_supervised(features, truth_path, paths["transactions"], model_dir,
                                seed=seed, train_fraction=train_fraction,
                                validation_fraction=0.2)
        model = load_supervised(model_dir)
        if not set(model["training_seeds"]) <= set(parts["train"]["wallet_address"].to_list()):
            raise AssertionError("Propagation used non-training seeds")
        train_matrix = parts["train"].select(NUMERICAL_FEATURE_NAMES).to_numpy()
        all_matrix = features.select(NUMERICAL_FEATURE_NAMES).to_numpy()
        forest = AnomalyModel(IsolationForestConfig(random_state=seed))
        forest.model.fit(train_matrix)
        raw_train = -forest.model.score_samples(train_matrix)
        raw_all = -forest.model.score_samples(all_matrix)
        anomaly_scores = np.searchsorted(np.sort(raw_train), raw_all, side="right") / len(raw_train)
        anomalies = features.select("wallet_address").with_columns(
            pl.Series("anomaly_score", raw_all),
            pl.Series("anomaly_percentile", 100 * anomaly_scores),
            pl.Series("detector_agreement", np.ones(len(features))))
        probabilities = score_supervised(features, model_dir, paths["transactions"])
        edges = typed_wallet_edges(normalized)
        propagated = propagate_risk(features.select("wallet_address"), edges,
                                    set(model["training_seeds"]))
        ranked = rank_leads(features, anomalies)
        full = score_priority(ranked, probabilities, propagated)
        no_propagation = score_priority(ranked, probabilities)
        no_supervision = score_priority(ranked, None, propagated)
        labels_set = training_labels(truth_path)
        no_network_probability = _alternative_probabilities(
            parts, features, labels_set, [name for name in FEATURES if name not in NETWORK_FEATURES], seed)
        no_network_propagation = propagate_risk(
            features.select("wallet_address"), edges.filter(pl.col("evidence_type") != "contextual"),
            set(model["training_seeds"]))
        no_network = score_priority(ranked, no_network_probability, no_network_propagation)
        pattern_columns = [name for name in full.columns if name.startswith("pattern_")
                           and name != "pattern_name"]
        unpatterned = ranked.with_columns(*[pl.lit(0.0).alias(name)
                                            for name in pattern_columns])
        no_patterns = score_priority(unpatterned, probabilities, propagated)
        all_wallets = features["wallet_address"].to_list()
        score_maps = {
            "trivial_prevalence": {wallet: card["splits"]["train"]["positive"] /
                                   (card["splits"]["train"]["positive"] +
                                    card["splits"]["train"]["negative"])
                                   for wallet in all_wallets},
            "behavior_only": dict(zip(all_wallets, anomaly_scores.tolist())),
            "supervised_alone": dict(probabilities.select("wallet_address", "supervised_probability").iter_rows()),
            "full_without_expansion": dict(full.select("wallet_address", "priority_score").iter_rows()),
            "no_propagation": dict(no_propagation.select("wallet_address", "priority_score").iter_rows()),
            "no_supervision": dict(no_supervision.select("wallet_address", "priority_score").iter_rows()),
            "no_network_correlation": dict(no_network.select("wallet_address", "priority_score").iter_rows()),
            "no_patterns": dict(no_patterns.select("wallet_address", "priority_score").iter_rows()),
        }
        score_maps["full_without_expansion"] = {wallet: value / 100 for wallet, value in
                                                 score_maps["full_without_expansion"].items()}
        score_maps["no_propagation"] = {wallet: value / 100 for wallet, value in
                                        score_maps["no_propagation"].items()}
        score_maps["no_supervision"] = {wallet: value / 100 for wallet, value in
                                        score_maps["no_supervision"].items()}
        score_maps["no_network_correlation"] = {wallet: value / 100 for wallet, value in
                                                 score_maps["no_network_correlation"].items()}
        score_maps["no_patterns"] = {wallet: value / 100 for wallet, value in
                                     score_maps["no_patterns"].items()}
        tables: dict[str, Any] = {}
        test_draws = cluster_resample_indices(parts["test"]["entity_cluster_id"].to_numpy(),
                                              seed=seed, resamples=resamples)
        for name, mapping in score_maps.items():
            validation_wallets = parts["validation"]["wallet_address"].to_list()
            test_wallets = parts["test"]["wallet_address"].to_list()
            y_validation = np.asarray([int(wallet in labels_set) for wallet in validation_wallets])
            y_test = np.asarray([int(wallet in labels_set) for wallet in test_wallets])
            validation_scores = np.asarray([mapping[wallet] for wallet in validation_wallets])
            test_scores = np.asarray([mapping[wallet] for wallet in test_wallets])
            threshold = choose_threshold(y_validation, validation_scores)
            ks = [20, 40, max(1, int(y_test.sum()))]
            ci = cluster_bootstrap(y_test, test_scores,
                                   parts["test"]["entity_cluster_id"].to_numpy(),
                                   threshold, ks, seed=seed, resamples=resamples,
                                   draw_indices=test_draws)
            tables[name] = {"data_source": "synthetic", "test_wallet_count": len(test_wallets),
                            "test_positive_count": int(y_test.sum()), "metrics": ci,
                            "calibration_bins": calibration_bins_with_ci(y_test, test_scores,
                                                                           test_draws),
                            "validation_threshold": threshold}
        sparse_test = parts["test"].filter(pl.col("transaction_count") <= 2)
        sparse_wallets = sparse_test["wallet_address"].to_list()
        sparse_labels = np.asarray([int(wallet in labels_set) for wallet in sparse_wallets])
        expanded, efficiency = _expansion_scores(edges, features,
            {wallet: score * 100 for wallet, score in score_maps["full_without_expansion"].items()},
            sparse_wallets)
        dense_wallets = _dense_wallets(edges)
        if not dense_wallets:
            raise ValueError("Profile has no wallet with at least 200 two-hop nodes")
        _, dense_efficiency = _expansion_scores(edges, features,
            {wallet: score * 100 for wallet, score in score_maps["full_without_expansion"].items()},
            dense_wallets, enforce_sufficiency=False)
        expanded_map = dict(zip(sparse_wallets, expanded.tolist()))
        all_test_wallets = parts["test"]["wallet_address"].to_list()
        all_test_labels = np.asarray([int(wallet in labels_set) for wallet in all_test_wallets])
        all_expanded = np.asarray([expanded_map.get(wallet,
            score_maps["full_without_expansion"][wallet]) for wallet in all_test_wallets])
        full_threshold = tables["full_without_expansion"]["validation_threshold"]
        tables["full_with_expansion"] = {
            "data_source": "synthetic", "test_wallet_count": len(all_test_wallets),
            "test_positive_count": int(all_test_labels.sum()),
            "metrics": cluster_bootstrap(all_test_labels, all_expanded,
                parts["test"]["entity_cluster_id"].to_numpy(), full_threshold,
                [20, 40, max(1, int(all_test_labels.sum()))], seed=seed + 101,
                resamples=resamples, draw_indices=test_draws),
            "calibration_bins": calibration_bins_with_ci(all_test_labels, all_expanded,
                                                           test_draws),
            "validation_threshold": full_threshold,
        }
        sparse_tables: dict[str, Any] = {}
        sparse_scores = {"behavior_only": np.asarray([score_maps["behavior_only"][w] for w in sparse_wallets]),
                         "full_without_expansion": np.asarray([score_maps["full_without_expansion"][w] for w in sparse_wallets]),
                         "full_with_expansion": expanded}
        sparse_ks = sorted({20, 40, max(1, int(sparse_labels.sum())),
                            max(1, round(0.01 * len(sparse_wallets))),
                            max(1, round(0.05 * len(sparse_wallets)))})
        k_definitions = {"fixed_20": 20, "fixed_40": 40,
                         "test_positive_count": max(1, int(sparse_labels.sum())),
                         "one_percent_wallets": max(1, round(0.01 * len(sparse_wallets))),
                         "five_percent_wallets": max(1, round(0.05 * len(sparse_wallets)))}
        sparse_draws = cluster_resample_indices(sparse_test["entity_cluster_id"].to_numpy(),
                                                seed=seed + 100, resamples=resamples)
        for name, values in sparse_scores.items():
            threshold = tables["behavior_only" if name == "behavior_only" else
                               "full_without_expansion"]["validation_threshold"]
            sparse_tables[name] = {"data_source": "synthetic", "test_wallet_count": len(sparse_wallets),
                                   "test_positive_count": int(sparse_labels.sum()),
                                   "metrics": cluster_bootstrap(sparse_labels, values,
                                        sparse_test["entity_cluster_id"].to_numpy(), threshold,
                                        sparse_ks, seed=seed + 100, resamples=resamples,
                                        draw_indices=sparse_draws),
                                   "k_values": k_definitions,
                                   "calibration_bins": calibration_bins_with_ci(sparse_labels,
                                                                                 values, sparse_draws)}
        paired: dict[str, Any] = {}
        for first, second in (("behavior_only", "full_without_expansion"),
                              ("full_without_expansion", "full_with_expansion")):
            first_threshold = tables["behavior_only" if first == "behavior_only" else
                                     "full_without_expansion"]["validation_threshold"]
            second_threshold = tables["full_without_expansion"]["validation_threshold"]
            paired[f"{second}_minus_{first}"] = paired_cluster_bootstrap_all(
                sparse_labels, sparse_scores[first], sparse_scores[second],
                sparse_test["entity_cluster_id"].to_numpy(),
                first_threshold, second_threshold, sparse_ks,
                seed=seed + 200, resamples=resamples, draw_indices=sparse_draws)
        shuffled = _alternative_probabilities(parts, features, labels_set, FEATURES,
                                               seed + 1000, shuffled=True)
        shuffled_scores = _wallet_scores(shuffled, "supervised_probability",
                                         parts["test"]["wallet_address"].to_list())
        shuffled_labels = np.asarray([int(wallet in labels_set) for wallet in
                                      parts["test"]["wallet_address"]])
        shuffle_metrics = cluster_bootstrap(
            shuffled_labels, shuffled_scores, parts["test"]["entity_cluster_id"].to_numpy(),
            0.5, [20], seed=seed + 1000, resamples=resamples,
            draw_indices=test_draws)
        test_wallets = parts["test"]["wallet_address"].to_list()
        ranking_hash = _hash_rankings(test_wallets,
            np.asarray([score_maps["full_without_expansion"][w] for w in test_wallets]))
        explanations, _ = explain_top_k(full, features, model_dir, paths["transactions"],
                                        top_k=20)
        explanation_hash = sha256(json.dumps(
            {wallet: item.model_dump(mode="json") for wallet, item in sorted(explanations.items())},
            sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        transfer = None
        if profile == "normal":
            transfer = _adversarial_transfer(
                root, seed, n_tx, model, forest, raw_train,
                np.asarray([int(wallet in labels_set) for wallet in test_wallets]),
                np.asarray([score_maps["full_without_expansion"][w] for w in test_wallets]),
                parts["test"]["entity_cluster_id"].to_numpy(),
                tables["full_without_expansion"]["validation_threshold"],
                set(model["training_seeds"]), resamples)
        return {"data_source": "synthetic", "seed": seed, "n_transactions": n_tx,
                "test_positive_count": int(sum(w in labels_set for w in test_wallets)),
                "tables": tables, "sparse": {"data_source": "synthetic", "tables": sparse_tables,
                                              "paired": paired, "efficiency": efficiency,
                                              "dense_efficiency": dense_efficiency},
                "label_shuffle": {"data_source": "synthetic", "test_positive_count": int(shuffled_labels.sum()),
                                  "test_wallet_count": len(shuffled_labels),
                                  "metrics": shuffle_metrics,
                                  "test_prevalence": float(shuffled_labels.mean())},
                "ranking_hash": ranking_hash, "explanation_hash": explanation_hash,
                "adversarial_transfer": transfer}


def _mean_spread(seeds: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    """Summarize independent synthetic generation and model seeds."""
    result: dict[str, dict[str, float | None]] = {}
    for table_name in seeds[0]["tables"]:
        metric_names = sorted({name for seed in seeds
                               for name in seed["tables"][table_name]["metrics"]})
        for metric_name in metric_names:
            values = [seed["tables"][table_name]["metrics"][metric_name]["value"]
                      for seed in seeds
                      if metric_name in seed["tables"][table_name]["metrics"]]
            available = np.asarray([value for value in values if value is not None], dtype=float)
            result[f"{table_name}.{metric_name}"] = {
                "mean": float(available.mean()) if len(available) else None,
                "standard_deviation": float(available.std(ddof=1)) if len(available) > 1 else None,
                "min": float(available.min()) if len(available) else None,
                "max": float(available.max()) if len(available) else None,
            }
    return result


def _pooled_sparse(profiles: dict[str, Any], resamples: int) -> dict[str, Any]:
    """Summarize paired per-seed effects with a separate seed-level bootstrap."""
    result: dict[str, Any] = {"data_source": "synthetic", "profiles": {}}
    for profile, section in profiles.items():
        seed_rows = section["seeds"]
        pooled: dict[str, Any] = {}
        first = seed_rows[0]["sparse"]["paired"]
        for comparison, metrics in first.items():
            pooled[comparison] = {}
            common = set(metrics).intersection(*[
                set(row["sparse"]["paired"][comparison]) for row in seed_rows[1:]])
            for metric_name in sorted(common):
                values = np.asarray([row["sparse"]["paired"][comparison][metric_name]["difference"]
                                     for row in seed_rows], dtype=float)
                generator = np.random.default_rng(8100 + len(metric_name) + len(comparison))
                draws = values[generator.integers(0, len(values), (resamples, len(values)))].mean(axis=1)
                interval = [float(np.quantile(draws, 0.025)),
                            float(np.quantile(draws, 0.975))]
                pooled[comparison][metric_name] = {
                    "mean_difference": float(values.mean()), "seed_bootstrap_ci95": interval,
                    "interpretation": "no detectable difference" if interval[0] <= 0 <= interval[1]
                    else "difference detected", "test_positive_counts":
                    [row["sparse"]["tables"]["behavior_only"]["test_positive_count"]
                     for row in seed_rows],
                }
        result["profiles"][profile] = {"data_source": "synthetic", "per_seed":
                                       [{"seed": row["seed"], **row["sparse"]}
                                        for row in seed_rows], "pooled": pooled}
    return result


def _real_public() -> dict[str, Any]:
    """Copy only labeled aggregate results from the separate public-data track."""
    result: dict[str, Any] = {}
    for dataset in ("elliptic", "bitcoinheist"):
        path = BACKEND / "data" / "analysis" / f"real_eval_{dataset}.json"
        if not path.is_file():
            result[dataset] = {"status": "not_evaluated", "data_source": "real_public"}
            continue
        source = json.loads(path.read_text(encoding="utf-8"))
        if source.get("data_source") != "real_public" or source.get("dataset") != dataset:
            raise ValueError("Invalid real-data report source")
        result[dataset] = {"status": source["status"], "data_source": "real_public",
                           "unit": source["unit"], "test_positive_count":
                           source["comparison"]["xgboost"]["positive"],
                           "test_count": source["comparison"]["xgboost"]["rows"],
                           "comparison": source["comparison"],
                           "data_sha256": source["data_sha256"]}
    return result


def _render(report: dict[str, Any]) -> str:
    lines = ["# Synthetic wallet evaluation", "",
             report["methodology"], "",
             ("Reliability bins and Brier scores treat each 0–1 ranking score as a "
              "probability-like diagnostic. Only the supervised probability is calibrated "
              "on validation; the blended priority is not a calibrated probability."), "",
             ("Synthetic data is generated by this project and is easier than reality. "
             "The public-label benchmarks have sampling bias. Elliptic's late-step collapse "
             "and BitcoinHeist's new-family result show behaviour shift and generalisation limits. "
             "Nothing here predicts field performance."), ""]
    for profile, section in report["profiles"].items():
        lines += [f"## {profile} profile", "", "Data source: `synthetic`.", "",
                  "| Seed | Variant | Test positives | Test wallets | Metric | Value (95% CI) |",
                  "| ---: | --- | ---: | ---: | --- | --- |"]
        for seed in section["seeds"]:
            for name, table in seed["tables"].items():
                for metric_name, item in table["metrics"].items():
                    interval = item["ci95"]
                    value = ("unavailable" if item["value"] is None or interval is None
                             else f"{item['value']:.4f} [{interval[0]:.4f}, {interval[1]:.4f}]")
                    lines.append(f"| {seed['seed']} | {name} | {table['test_positive_count']} | "
                                 f"{table['test_wallet_count']} | {metric_name} | {value} |")
        lines += ["", "Mean and spread across seeds (only metrics shared by all five runs):", "",
                  "| Variant | Metric | Mean | Standard deviation | Minimum | Maximum |",
                  "| --- | --- | ---: | ---: | ---: | ---: |"]
        for key, summary in section["mean_spread"].items():
            variant, metric_name = key.split(".", 1)
            if not all(metric_name in seed["tables"][variant]["metrics"]
                       for seed in section["seeds"]):
                continue
            if any(summary[field] is None for field in
                   ("mean", "standard_deviation", "min", "max")):
                continue
            lines.append(f"| {variant} | {metric_name} | {summary['mean']:.4f} | "
                         f"{summary['standard_deviation']:.4f} | "
                         f"{summary['min']:.4f} | {summary['max']:.4f} |")
        lines += ["", "Full-model reliability bins; Brier scores appear above. Other variants' bins are in the JSON report.", "",
                  "| Seed | Test positives | Bin | Wallets | Mean score (95% CI) | Observed fraction (95% CI) |",
                  "| ---: | ---: | --- | ---: | --- | --- |"]
        for seed in section["seeds"]:
            table = seed["tables"]["full_without_expansion"]
            for bin_row in table["calibration_bins"]:
                score_ci = bin_row["mean_probability_ci95"]
                observed_ci = bin_row["observed_fraction_ci95"]
                if score_ci is None or observed_ci is None:
                    continue
                lines.append(f"| {seed['seed']} | {table['test_positive_count']} | "
                             f"[{bin_row['lower']:.1f}, {bin_row['upper']:.1f}) | "
                             f"{bin_row['count']} | {bin_row['mean_probability']:.4f} "
                             f"[{score_ci[0]:.4f}, {score_ci[1]:.4f}] | "
                             f"{bin_row['observed_fraction']:.4f} "
                             f"[{observed_ci[0]:.4f}, {observed_ci[1]:.4f}] |")
        lines += [""]
    lines += ["## Sparse wallets, 1–2 transactions", "",
              ("Per-seed paired cluster-bootstrap differences and every K are in the JSON report. "
               "An interval containing zero means no detectable difference."), ""]
    lines += ["| Profile | Seed | Method | Test positives | Test wallets | Metric | Value (95% CI) |",
              "| --- | ---: | --- | ---: | ---: | --- | --- |"]
    for profile, section in report["profiles"].items():
        for seed in section["seeds"]:
            for method, table in seed["sparse"]["tables"].items():
                for metric_name, metric in table["metrics"].items():
                    interval = metric["ci95"]
                    value = ("unavailable" if metric["value"] is None or interval is None
                             else f"{metric['value']:.4f} [{interval[0]:.4f}, {interval[1]:.4f}]")
                    lines.append(f"| {profile} | {seed['seed']} | {method} | "
                                 f"{table['test_positive_count']} | {table['test_wallet_count']} | "
                                 f"{metric_name} | {value} |")
    lines += ["", "Sparse K values by seed (including K equal to test positives):", "",
              "| Profile | Seed | Test positives | K=1% | K=5% |",
              "| --- | ---: | ---: | ---: | ---: |"]
    for profile, section in report["profiles"].items():
        for seed in section["seeds"]:
            values = seed["sparse"]["tables"]["behavior_only"].get("k_values")
            if values is None:
                continue
            lines.append(f"| {profile} | {seed['seed']} | {values['test_positive_count']} | "
                         f"{values['one_percent_wallets']} | {values['five_percent_wallets']} |")
    lines += ["", ("Paired effects are second minus first, with 1,000 cluster resamples per seed. "
                   "The pooled interval resamples the five independent seed effects."), "",
              "| Profile | Comparison | Seed | Test positives | Metric | Difference (95% CI) | Interpretation |",
              "| --- | --- | ---: | ---: | --- | --- | --- |"]
    for profile, section in report["profiles"].items():
        for seed in section["seeds"]:
            for name, metrics in seed["sparse"]["paired"].items():
                for metric_name, item in metrics.items():
                    lines.append(f"| {profile} | {name} | {seed['seed']} | "
                                 f"{seed['sparse']['tables']['behavior_only']['test_positive_count']} | "
                                 f"{metric_name} | {item['difference']:.4f} "
                                 f"[{item['ci95'][0]:.4f}, {item['ci95'][1]:.4f}] | "
                                 f"{item['interpretation']} |")
        for name, metrics in report["sparse"]["profiles"][profile]["pooled"].items():
            for metric_name, item in metrics.items():
                lines.append(f"| {profile} | {name} | pooled | "
                             f"{','.join(str(x) for x in item['test_positive_counts'])} | "
                             f"{metric_name} | {item['mean_difference']:.4f} "
                             f"[{item['seed_bootstrap_ci95'][0]:.4f}, "
                             f"{item['seed_bootstrap_ci95'][1]:.4f}] | {item['interpretation']} |")
        expansion = report["sparse"]["profiles"][profile]["pooled"][
            "full_with_expansion_minus_full_without_expansion"]["precision_at_20"]
        interval = expansion["seed_bootstrap_ci95"]
        if interval[0] <= 0 <= interval[1]:
            lines.append(f"\n{profile}: expansion has no detectable difference in sparse P@20 across seeds.")
        elif interval[0] > 0:
            lines.append(f"\n{profile}: expansion improves sparse P@20 across seeds under this synthetic protocol.")
        else:
            lines.append(f"\n{profile}: expansion lowers sparse P@20 across seeds under this synthetic protocol.")
    lines += ["", "## Expansion and counterfactual efficiency", "",
              ("Sparse and dense two-hop measurements use the same bounded engine. Dense wallets "
               "are selected without labels when their full two-hop neighborhood has at least 200 nodes. "
               "The dense test forces expansion to measure engine work; the sparse comparison "
               "skips wallets whose sufficiency is not LOW."), "",
              "| Profile | Seed | Set | Wallets | Skipped | Naive two-hop nodes | Inspected | Useful items | Counterfactual removals | Seconds per wallet |",
              "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for profile, section in report["profiles"].items():
        for seed in section["seeds"]:
            for name, item in (("sparse", seed["sparse"]["efficiency"]),
                               ("dense", seed["sparse"]["dense_efficiency"])):
                lines.append(f"| {profile} | {seed['seed']} | {name} | {item['wallet_count']} | "
                             f"{item.get('sufficiency_skipped_wallet_count', 0)} | "
                             f"{item['naive_two_hop_nodes']} | {item['nodes_inspected']} | "
                             f"{item['useful_evidence_items_found']} | "
                             f"{item['counterfactual_removals']} | {item['seconds_per_wallet']:.6f} |")
    lines += ["", "## Label shuffle", "",
              "Training and validation labels are permuted independently; test labels are untouched.", ""]
    for profile, section in report["profiles"].items():
        for seed in section["seeds"]:
            control = seed["label_shuffle"]
            interval = control["metrics"]["pr_auc"]["ci95"]
            prevalence_in_interval = interval[0] <= control["test_prevalence"] <= interval[1]
            lines.append(f"- {profile}, seed {seed['seed']}: PR-AUC "
                         f"{control['metrics']['pr_auc']['value']:.6f} "
                         f"(95% CI [{interval[0]:.6f}, {interval[1]:.6f}]); "
                         f"test prevalence {control['test_prevalence']:.6f}; "
                         f"test positives {control['test_positive_count']}; "
                         f"prevalence within interval: {prevalence_in_interval}.")
    lines += ["", "## Normal-trained model on adversarial profile", "",
              ("The model and threshold are frozen after normal training and validation. "
              "Independent cluster bootstraps estimate adversarial minus normal test differences. "
              "The generator adds peel decoy outputs, shared IP noise, timestamp shifts of up to "
              "120 seconds and amount jitter in normal traffic. Decoys can disrupt peeling rules; "
              "shared IPs affect network correlation; time shifts affect burst and temporal matching; "
              "amount jitter can disturb equal-output and change-amount cues. The generator does "
              "not model every field evasion."), "",
              "| Seed | Normal positives | Adversarial positives | Metric | Adversarial minus normal (95% CI) |",
              "| ---: | ---: | ---: | --- | --- |"]
    for seed, item in zip(report["profiles"]["normal"]["seeds"],
                          report["adversarial_transfer"]["seeds"], strict=True):
        for metric_name, difference in item["adversarial_minus_normal"].items():
            interval = difference["ci95"]
            if difference["value"] is None or interval is None:
                continue
            lines.append(f"| {seed['seed']} | {item['normal_test_positive_count']} | "
                         f"{item['adversarial_test_positive_count']} | {metric_name} | "
                         f"{difference['value']:.4f} [{interval[0]:.4f}, {interval[1]:.4f}] |")
    lines += ["", "## Reproducibility", "",
              (f"Two full runs gave identical ranking and explanation hashes: "
               f"{report['reproducibility']['identical']}."), ""]
    lines += ["", "## Docker scale and API latency", ""]
    if report["scale"].get("runs"):
        lines += [("Measured stage times, cumulative peak memory, storage and 200-call latency "
                   "tables are in `docs/benchmarks.md`. The five-million-row capacity decision "
                   "is recorded there."), ""]
    else:
        lines += ["Status: not evaluated.", ""]
    lines += ["", "## Real public labels: separate benchmark", "",
              "These models do not feed the wallet alert pipeline.", "",
              "| Dataset | Data source | Test positives | XGBoost PR-AUC | Trivial PR-AUC |",
              "| --- | --- | ---: | ---: | ---: |"]
    for name, value in report["real_public"].items():
        if value["status"] != "evaluated":
            lines.append(f"| {name} | real_public | unavailable | unavailable | unavailable |")
        else:
            comparison = value["comparison"]
            lines.append(f"| {name} | real_public | {value['test_positive_count']} | "
                         f"{comparison['xgboost']['pr_auc']:.6f} | "
                         f"{comparison['trivial_prevalence']['pr_auc']:.6f} |")
    return "\n".join(lines) + "\n"


def _run_isolated(
    profile: str, seed: int, n_tx: int, resamples: int, output: Path,
    *, reuse: bool = True,
) -> dict[str, Any]:
    """Run one seed in a fresh process and resume only complete matching results."""
    if reuse and output.is_file():
        cached = json.loads(output.read_text(encoding="utf-8"))
        if (cached["seed"] == seed and cached["n_transactions"] == n_tx and
                cached["data_source"] == "synthetic"):
            print(f"{profile} seed={seed} test_positives={cached['test_positive_count']} "
                  "reused=complete_cache", flush=True)
            return cached
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = output.with_suffix(".pending")
    subprocess.run([
        sys.executable, str(Path(__file__).resolve()),
        "--one-profile", profile, "--one-seed", str(seed),
        "--n-tx", str(n_tx), "--resamples", str(resamples),
        "--output", str(pending),
    ], cwd=BACKEND, check=True)
    pending.replace(output)
    return json.loads(output.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n-tx", type=int, default=50_000)
    parser.add_argument("--seeds", nargs="+", type=int, default=list(DEFAULT_SEEDS))
    parser.add_argument("--resamples", type=int, default=1000)
    parser.add_argument("--one-profile", choices=PROFILE_NAMES)
    parser.add_argument("--one-seed", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.n_tx < 100 or len(args.seeds) < 1 or args.resamples < 1000:
        parser.error("Invalid evaluation size or resamples")
    if args.one_profile is not None:
        if args.one_seed is None or args.output is None:
            parser.error("Isolated seed requires --one-seed and --output")
        start = perf_counter()
        result = evaluate_one(args.one_profile, args.one_seed, args.n_tx, args.resamples)
        args.output.write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
        print(f"{args.one_profile} seed={args.one_seed} "
              f"test_positives={result['test_positive_count']} "
              f"seconds={perf_counter() - start:.3f}", flush=True)
        return
    source_files = [Path(__file__).resolve(), *sorted((BACKEND / "app" / "ml").rglob("*.py")),
                    *sorted((BACKEND / "app" / "pipeline").rglob("*.py")),
                    *sorted((BACKEND / "scripts").glob("generate_dataset.py"))]
    source_hash = sha256(b"".join(path.read_bytes() for path in source_files)).hexdigest()[:16]
    work = BACKEND / "data" / "analysis" / "phase7_seed_cache" / source_hash
    profiles: dict[str, Any] = {}
    for profile in PROFILE_NAMES:
        seeds = []
        for seed in args.seeds:
            output = work / f"{profile}_{seed}_{args.n_tx}_{args.resamples}.json"
            seeds.append(_run_isolated(profile, seed, args.n_tx, args.resamples, output))
        profiles[profile] = {"data_source": "synthetic", "seeds": seeds,
                             "mean_spread": _mean_spread(seeds)}
    repeated = _run_isolated("normal", args.seeds[0], args.n_tx,
                             args.resamples, work / "normal_repeat.json", reuse=False)
    original = profiles["normal"]["seeds"][0]
    reproducibility = {
        "data_source": "synthetic", "seed": args.seeds[0],
        "ranking_hash_first": original["ranking_hash"],
        "ranking_hash_second": repeated["ranking_hash"],
        "explanation_hash_first": original["explanation_hash"],
        "explanation_hash_second": repeated["explanation_hash"],
        "identical": (original["ranking_hash"] == repeated["ranking_hash"] and
                      original["explanation_hash"] == repeated["explanation_hash"]),
    }
    if not reproducibility["identical"]:
        raise AssertionError("Two identical full runs produced different hashes")
    report: dict[str, Any] = {"status": "evaluated", "data_source": "synthetic",
              "methodology": "Chronological complete-entity split; training-only fit and seeds; validation-only calibration and thresholds; cluster bootstrap on test.",
              "profiles": profiles, "sparse": _pooled_sparse(profiles, args.resamples),
              "adversarial_transfer": {"data_source": "synthetic", "seeds":
                                       [seed["adversarial_transfer"] for seed in profiles["normal"]["seeds"]]},
              "label_shuffle": {"data_source": "synthetic", "profiles": {
                  profile: [{"seed": row["seed"], **row["label_shuffle"]}
                            for row in section["seeds"]]
                  for profile, section in profiles.items()}},
              "expansion_efficiency": {"data_source": "synthetic", "sparse": {
                  profile: [{"seed": row["seed"], **row["sparse"]["efficiency"]}
                            for row in section["seeds"]]
                  for profile, section in profiles.items()},
                  "dense": {profile: [{"seed": row["seed"],
                                       **row["sparse"]["dense_efficiency"]}
                                      for row in section["seeds"]]
                            for profile, section in profiles.items()}},
              "reproducibility": reproducibility,
              "scale": {"status": "not_evaluated"}, "real_public": _real_public()}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (ROOT / "docs" / "evaluation.md").write_text(_render(report), encoding="utf-8")


if __name__ == "__main__":
    main()
