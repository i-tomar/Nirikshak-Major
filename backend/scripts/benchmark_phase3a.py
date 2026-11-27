"""Measure all Phase 3A stages on a full generated row count inside Docker."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import polars as pl

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.ml.clustering import build_entity_clusters, run_behavioral_clustering
from app.ml.features import extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.pipeline.streaming import ingest_file
from scripts.benchmark_ingest import peak_ram_mib, write_source


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=1_000_000)
    arguments = parser.parse_args()
    if arguments.rows < 1:
        parser.error("rows must be positive")
    with TemporaryDirectory(dir=BACKEND / "data") as temporary:
        root = Path(temporary)
        source = root / "source.csv"
        output = root / "normalized"
        write_source(source, arguments.rows, "csv")
        timings = {}

        def stage(name: str, operation):
            started = perf_counter()
            result = operation()
            timings[name] = {
                "seconds": round(perf_counter() - started, 3),
                "process_peak_mib_so_far": round(peak_ram_mib(), 1),
            }
            print(json.dumps({"stage": name, **timings[name]}), flush=True)
            return result

        ingestion = stage(
            "ingestion_with_correlation", lambda: ingest_file(source, output)
        )
        if ingestion["valid_rows"] != arguments.rows or ingestion["rejected_rows"]:
            raise RuntimeError("Benchmark source row count mismatch")
        patterns = stage("detectors", lambda: detect_patterns(output))
        assignments, profiles = stage(
            "entity_clustering", lambda: build_entity_clusters(output, patterns)
        )
        features = stage(
            "features",
            lambda: extract_wallet_features(
                output, assignments, profiles, pattern_membership(patterns)
            ),
        )
        leads = features.select("wallet_address").with_columns(
            pl.lit(0.0).alias("risk_score"), pl.lit(False).alias("is_outlier")
        )
        behavioral, _ = stage(
            "behavioral_clustering",
            lambda: run_behavioral_clustering(features, leads=leads),
        )
        print(
            json.dumps(
                {
                    "rows": arguments.rows,
                    "wallets": len(features),
                    "entity_clusters": len(profiles),
                    "behavioral_clusters": behavioral.total_clusters,
                    "patterns": len(patterns),
                    "timings": timings,
                    "peak_process_mib": round(peak_ram_mib(), 1),
                },
                sort_keys=True,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
