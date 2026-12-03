"""Measure model training and scoring on every row of the Phase 1 scale fixture."""

import csv
import json
import subprocess
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import polars as pl
from app.ml.anomaly import AnomalyModel
from app.ml.clustering import build_entity_clusters
from app.ml.detail import generate_details
from app.ml.features import extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.propagation import propagate_risk, typed_wallet_edges
from app.ml.risk import rank_leads, score_priority
from app.ml.sparse import counterfactual_check, expand_evidence, sparse_config
from app.ml.supervised import (
    attach_feature_time,
    chronological_group_split,
    file_sha256,
    load_supervised,
    score_supervised,
    train_supervised,
)
from app.pipeline.streaming import ingest_file
from scripts.benchmark_ingest import peak_ram_mib, write_source
from scripts.benchmark_ingest import row as benchmark_row


def write_sparse_scale_source(path: Path, count: int, sparse_transactions: int = 1_000) -> None:
    """Stream all source rows, assigning distinct wallets to a declared sparse slice."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(benchmark_row(0)))
        writer.writeheader()
        for index in range(count):
            item = benchmark_row(index)
            if index < sparse_transactions:
                item["input_addresses"] = [f"sparse-source-{index}"]
                item["output_addresses"] = [f"sparse-target-{index}"]
            writer.writerow({key: json.dumps(value) if isinstance(value, list) else value
                             for key, value in item.items()})


def train(directory: Path, with_explanations: bool = False, with_sparse: bool = False) -> None:
    """Measure in a fresh process so peak RSS excludes source generation."""
    started = perf_counter()
    normalized = directory / "normalized"
    patterns = detect_patterns(normalized)
    assignments, profiles = build_entity_clusters(normalized, patterns)
    features = extract_wallet_features(
        normalized, assignments, profiles, pattern_membership(patterns)
    )
    prepared = perf_counter()
    addresses = features["wallet_address"].to_list()
    # The Phase 1 scale fixture has no labels. Use reproducible arbitrary labels for throughput only.
    benchmark_labels = {
        address: {"label": "suspicious"}
        for address in addresses
        if int(sha256(address.encode()).hexdigest()[:8], 16) % 20 == 0
    }
    truth = directory / "benchmark_labels.json"
    truth.write_text(json.dumps({"wallets": benchmark_labels}), encoding="utf-8")
    card = train_supervised(
        features, truth, normalized / "transactions.parquet", directory / "models"
    )
    trained = perf_counter()
    baseline = AnomalyModel().fit_score(features, directory / "models" / "baseline")
    probabilities = score_supervised(
        features, directory / "models", normalized / "transactions.parquet"
    )
    artifact = load_supervised(directory / "models")
    seeds = set(artifact["training_seeds"])
    if not seeds:
        train_rows = chronological_group_split(
            attach_feature_time(features, normalized / "transactions.parquet")
        ).filter(pl.col("split") == "train")
        candidates = train_rows.filter(
            pl.col("wallet_address").is_in(sorted(benchmark_labels))
        ).sort("wallet_address")["wallet_address"]
        seeds = {candidates[0]}
    edges = typed_wallet_edges(normalized)
    propagation = propagate_risk(features.select("wallet_address"), edges, seeds)
    leads = score_priority(rank_leads(features, baseline), probabilities, propagation)
    scored = perf_counter()
    if with_explanations or with_sparse:
        dataset_hash = file_sha256(normalized / "transactions.parquet")
        leads = leads.with_columns(
            pl.lit(dataset_hash).alias("dataset_sha256"),
            pl.lit(dataset_hash[:16]).alias("run_id"),
            pl.lit("synthetic").alias("data_source"),
            pl.lit("3b-1").alias("model_version"),
            pl.lit("2b-1").alias("correlation_rule_version"),
        )
        features.write_parquet(directory / "features.parquet")
        leads.write_parquet(directory / "leads.parquet")
        if with_sparse:
            sparse_edges = (edges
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
            sparse_edges.write_parquet(directory / "sparse_edges.parquet")
        (directory / "patterns.json").write_text(json.dumps([
            {"pattern_id": item.pattern_id, "pattern_type": item.pattern_type,
             "member_txids": item.member_txids,
             "member_addresses": item.member_addresses,
             "confidence": item.confidence} for item in patterns
        ]), encoding="utf-8")
    assert len(leads) == len(features) and len(features) >= 200_000
    print(
        json.dumps(
            {
                "rows": 1_000_000,
                "wallets": len(features),
                "model_features": len(card["features"]),
                "preparation_seconds": round(prepared - started, 3),
                "training_seconds": round(trained - prepared, 3),
                "scoring_seconds": round(scored - trained, 3),
                "process_peak_mib": round(peak_ram_mib(), 1),
                "benchmark_labels": "arbitrary_hash_throughput_only",
                "propagation_seeds": len(seeds),
            },
            sort_keys=True,
        ),
        flush=True,
    )
    if with_explanations:
        subprocess.run([
            sys.executable, str(Path(__file__).resolve()), "--explain", str(directory)
        ], check=True)
    if with_sparse:
        subprocess.run([
            sys.executable, str(Path(__file__).resolve()), "--sparse", str(directory)
        ], check=True)


def sparse_benchmark(directory: Path) -> None:
    """Measure 1,000 sparse expansions over indexed two-hop candidate edges."""
    started = perf_counter()
    leads = pl.read_parquet(directory / "leads.parquet")
    sparse = leads.filter(pl.col("transaction_count") <= 2).sort("wallet_address")
    if len(sparse) < 1_000:
        raise ValueError("Scale fixture has fewer than 1,000 sparse wallets")
    selected = sparse.head(1_000)["wallet_address"].to_list()
    path = directory / "sparse_edges.parquet"
    first = pl.scan_parquet(path).filter(
        pl.col("source").is_in(selected) | pl.col("target").is_in(selected)
    ).collect()
    first_neighbors = sorted(set(first["source"].to_list() + first["target"].to_list()))
    second = pl.scan_parquet(path).filter(
        pl.col("source").is_in(first_neighbors) | pl.col("target").is_in(first_neighbors)
    ).collect()
    edges = pl.concat([first, second]).unique()
    adjacency: dict[str, list[dict[str, object]]] = {}
    for row in edges.iter_rows(named=True):
        for address in (str(row["source"]), str(row["target"])):
            adjacency.setdefault(address, []).append(row)
    priorities = dict(leads.select("wallet_address", "priority_score").iter_rows())
    last_seen = dict(leads.select("wallet_address", "last_seen").iter_rows())
    settings = sparse_config()
    inspected = 0
    counterfactuals = 0
    for wallet in selected:
        immediate = adjacency.get(wallet, [])
        neighbors = {str(edge["source"]) for edge in immediate} | {
            str(edge["target"]) for edge in immediate}
        candidate: dict[str, dict[str, object]] = {}
        for address in neighbors:
            if len(adjacency.get(address, [])) > settings["hub_degree_cap"]:
                continue
            for edge in adjacency.get(address, []):
                candidate[str(edge["source"]) + ":" + str(edge["target"]) + ":"
                          + str(edge["evidence_type"])] = edge
        for edge in immediate:
            candidate[str(edge["source"]) + ":" + str(edge["target"]) + ":"
                      + str(edge["evidence_type"])] = edge
        expanded = expand_evidence(wallet, list(candidate.values()), priorities,
                                   float(priorities[wallet]), config=settings,
                                   reference_time=datetime.fromisoformat(str(last_seen[wallet])))
        checked = counterfactual_check(float(priorities[wallet]),
                                       expanded["added_neighbors"],
                                       top_k=settings["counterfactual_top_k"],
                                       fragile_drop_fraction=settings["fragile_drop_fraction"],
                                       context_cap=settings["priority_context_cap"])
        inspected += expanded["nodes_inspected"]
        counterfactuals += len(checked["removals"])
    elapsed = perf_counter() - started
    print(json.dumps({"stage": "phase6_sparse_expansion", "source_rows": 1_000_000,
                      "wallets": len(leads), "sparse_wallets_processed": len(selected),
                      "nodes_inspected": inspected, "counterfactual_removals": counterfactuals,
                      "elapsed_seconds": round(elapsed, 3),
                      "seconds_per_wallet": round(elapsed / len(selected), 6),
                      "process_peak_mib": round(peak_ram_mib(), 1)},
                     sort_keys=True), flush=True)


def explain(directory: Path) -> None:
    """Measure the bounded explanation stage in a fresh process."""
    started = perf_counter()
    features = pl.read_parquet(directory / "features.parquet")
    leads = pl.read_parquet(directory / "leads.parquet")
    patterns = json.loads((directory / "patterns.json").read_text(encoding="utf-8"))
    normalized = directory / "normalized"
    paths = {name: normalized / f"{name}.parquet" for name in (
        "transactions", "tx_inputs", "tx_outputs", "correlations"
    )}
    details, importance, _ = generate_details(
        leads, features, patterns, paths, directory / "models", top_k=2_000,
        run_at="benchmark-run",
    )
    details.write_parquet(directory / "explanations.parquet", compression="zstd")
    print(json.dumps({
        "stage": "phase5_explanations", "source_rows": 1_000_000,
        "wallets": len(features), "top_k": 2_000,
        "explained_rows": len(details), "importance_features": len(importance),
        "elapsed_seconds": round(perf_counter() - started, 3),
        "process_peak_mib": round(peak_ram_mib(), 1),
    }, sort_keys=True), flush=True)


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] in {"--train", "--train-explain", "--train-sparse"}:
        train(Path(sys.argv[2]), with_explanations=sys.argv[1] == "--train-explain",
              with_sparse=sys.argv[1] == "--train-sparse")
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--explain":
        explain(Path(sys.argv[2]))
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--sparse":
        sparse_benchmark(Path(sys.argv[2]))
        return
    with TemporaryDirectory(dir=BACKEND / "data") as temp:
        root = Path(temp)
        if "--with-sparse" in sys.argv:
            write_sparse_scale_source(root / "source.csv", 1_000_000)
        else:
            write_source(root / "source.csv", 1_000_000, "csv")
        summary = ingest_file(root / "source.csv", root / "normalized")
        assert summary["valid_rows"] == 1_000_000 and summary["rejected_rows"] == 0
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()),
             "--train-explain" if "--with-explanations" in sys.argv else
             "--train-sparse" if "--with-sparse" in sys.argv else "--train", str(root)],
            check=True,
        )


if __name__ == "__main__":
    main()
