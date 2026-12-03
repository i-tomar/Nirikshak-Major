"""Train Phase 3B models against a seeded normalized synthetic dataset."""

import json
import os
import sys
from pathlib import Path
from time import perf_counter

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.ml.analyzer import run_full_analysis
from app.ml.anomaly import AnomalyModel
from app.ml.clustering import build_entity_clusters
from app.ml.features import extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.supervised import train_dna_centroids, train_supervised
from app.pipeline.storage import get_parquet_paths
from scripts.benchmark_ingest import peak_ram_mib


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    paths = get_parquet_paths()
    labels = root / "data" / "ground_truth.json"
    if not labels.is_file():
        raise FileNotFoundError("Synthetic training labels are unavailable")
    started = perf_counter()
    patterns = detect_patterns()
    assignments, profiles = build_entity_clusters(patterns=patterns)
    features = extract_wallet_features(
        entity_assignments=assignments,
        entity_profiles=profiles,
        membership=pattern_membership(patterns),
    )
    prepared = perf_counter()
    output = root / "models" / "phase3b"
    card = train_supervised(features, labels, paths["transactions"], output)
    dna_card = train_dna_centroids(features, labels, paths["transactions"], output)
    trained = perf_counter()
    baseline = AnomalyModel().fit_score(features, output / "baseline")
    baseline_done = perf_counter()
    controls = [
        train_supervised(
            features,
            labels,
            paths["transactions"],
            output,
            seed=seed,
            shuffled=True,
        )["test_metrics"]
        for seed in range(42, 52)
    ]
    shuffled_metrics = {
        name: sum(item[name] for item in controls) / len(controls)
        for name in ("pr_auc", "roc_auc")
    }
    control_done = perf_counter()
    os.environ["NIRIKSHAK_VERIFIED_MODEL_DIR"] = str(output)
    summary = run_full_analysis()
    scored = perf_counter()
    print(
        json.dumps(
            {
                "wallets": len(features),
                "features": len(card["features"]),
                "dna_training_wallets": dna_card["training_wallet_count"],
                "test_metrics": card["test_metrics"],
                "shuffled_test_metrics_mean": shuffled_metrics,
                "shuffle_repetitions": len(controls),
                "baseline_rows": len(baseline),
                "analysis_status": summary.status,
                "prepare_seconds": round(prepared - started, 3),
                "train_seconds": round(trained - prepared, 3),
                "baseline_seconds": round(baseline_done - trained, 3),
                "shuffle_seconds": round(control_done - baseline_done, 3),
                "score_seconds": round(scored - control_done, 3),
                "process_peak_mib": round(peak_ram_mib(), 1),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
