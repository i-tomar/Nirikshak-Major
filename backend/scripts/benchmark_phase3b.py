"""Measure model training and scoring on every row of the Phase 1 scale fixture."""

import json
import subprocess
import sys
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


def train(directory: Path, with_explanations: bool = False) -> None:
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
    propagation = propagate_risk(
        features.select("wallet_address"), typed_wallet_edges(normalized), seeds
    )
    leads = score_priority(rank_leads(features, baseline), probabilities, propagation)
    scored = perf_counter()
    if with_explanations:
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
        (directory / "patterns.json").write_text(json.dumps([
            {"pattern_id": item.pattern_id, "pattern_type": item.pattern_type,
             "member_txids": item.member_txids,
             "member_addresses": item.member_addresses,
             "confidence": item.confidence} for item in patterns
        ]), encoding="utf-8")
    assert len(leads) == len(features) and len(features) == 200_000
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
    if len(sys.argv) == 3 and sys.argv[1] in {"--train", "--train-explain"}:
        train(Path(sys.argv[2]), with_explanations=sys.argv[1] == "--train-explain")
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--explain":
        explain(Path(sys.argv[2]))
        return
    with TemporaryDirectory(dir=BACKEND / "data") as temp:
        root = Path(temp)
        write_source(root / "source.csv", 1_000_000, "csv")
        summary = ingest_file(root / "source.csv", root / "normalized")
        assert summary["valid_rows"] == 1_000_000 and summary["rejected_rows"] == 0
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()),
             "--train-explain" if "--with-explanations" in sys.argv else "--train", str(root)],
            check=True,
        )


if __name__ == "__main__":
    main()
