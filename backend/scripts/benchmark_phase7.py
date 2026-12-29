"""Offline Docker scale and API latency benchmark, isolated in a named data volume."""

import argparse
import csv
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import numpy as np
import polars as pl
from app.graph.builder import build_investigation_graph
from app.main import app
from app.ml.analyzer import run_full_analysis
from app.ml.clustering import build_entity_clusters
from app.ml.features import extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.supervised import train_supervised
from app.pipeline.correlation import build_correlations
from app.pipeline.streaming import ingest_file
from fastapi.testclient import TestClient
from scripts.benchmark_ingest import peak_ram_mib
from scripts.benchmark_ingest import row as benchmark_row

from scripts.evaluate import _dense_wallets, _expansion_scores


def write_scale_source(path: Path, rows: int) -> None:
    """Stream sparse, dense and regular topology without omitting source rows."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(benchmark_row(0)))
        writer.writeheader()
        for index in range(rows):
            item = benchmark_row(index)
            if index < 1000:
                item["input_addresses"] = [f"sparse-source-{index}"]
                item["output_addresses"] = [f"sparse-target-{index}"]
            elif index < 1500:
                item["input_addresses"] = ["dense-hub"]
                item["output_addresses"] = [f"dense-spoke-{index - 1000}"]
            elif index < 2000:
                item["input_addresses"] = [f"dense-spoke-{index - 1500}"]
                item["output_addresses"] = [f"dense-leaf-{index - 1500}"]
            writer.writerow({key: json.dumps(value) if isinstance(value, list) else value
                             for key, value in item.items()})


def _container_peak_mib() -> float | None:
    path = Path("/sys/fs/cgroup/memory.peak")
    return int(path.read_text(encoding="utf-8")) / 1048576 if path.is_file() else None


def _memory_capacity_mib() -> dict[str, float | None]:
    """Record the cgroup limit and Docker VM memory available to the run."""
    cgroup = Path("/sys/fs/cgroup/memory.max")
    raw_limit = cgroup.read_text(encoding="utf-8").strip() if cgroup.is_file() else "max"
    cgroup_mib = int(raw_limit) / 1048576 if raw_limit.isdigit() else None
    meminfo = Path("/proc/meminfo")
    vm_mib = None
    if meminfo.is_file():
        first = meminfo.read_text(encoding="utf-8").splitlines()[0]
        vm_mib = int(first.split()[1]) / 1024
    available = [value for value in (cgroup_mib, vm_mib) if value is not None]
    return {"cgroup_limit_mib": cgroup_mib, "docker_vm_total_mib": vm_mib,
            "effective_memory_limit_mib": min(available) if available else None}


def _storage_bytes(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _latency(client: TestClient, method: str, path: str, *, calls: int = 200) -> dict[str, float | int]:
    timings = []
    for _ in range(calls):
        start = perf_counter()
        response = client.request(method, path, json={} if method == "POST" else None)
        timings.append((perf_counter() - start) * 1000)
        if response.status_code != 200:
            raise RuntimeError(f"API benchmark failed: {path}, HTTP {response.status_code}")
    return {"calls": calls, "median_ms": float(np.median(timings)),
            "p95_ms": float(np.percentile(timings, 95))}


def expansion_benchmark(kind: str, output: Path) -> None:
    """Measure sparse or dense expansion and counterfactuals in a fresh process."""
    benchmark_start = perf_counter()
    analysis = BACKEND / "data" / "analysis"
    source = pl.scan_parquet(analysis / "sparse_edges.parquet")
    if kind == "sparse":
        edges = source.filter(pl.col("source").str.starts_with("sparse-") |
                              pl.col("target").str.starts_with("sparse-")).collect()
        selected = (pl.scan_parquet(analysis / "investigative_leads.parquet")
                    .filter(pl.col("wallet_address").str.starts_with("sparse-") &
                            (pl.col("transaction_count") <= 2))
                    .sort("wallet_address").head(1000).select("wallet_address")
                    .collect()["wallet_address"].to_list())
    else:
        edges = source.filter(pl.col("source").str.starts_with("dense-") |
                              pl.col("target").str.starts_with("dense-")).collect()
        selected = _dense_wallets(edges, minimum=200, limit=20)
    if not selected:
        raise ValueError(f"No {kind} wallets in scale fixture")
    features = pl.read_parquet(analysis / "wallet_features.parquet")
    leads = pl.read_parquet(analysis / "investigative_leads.parquet")
    scores = dict(leads.select("wallet_address", "priority_score").iter_rows())
    _, raw = _expansion_scores(edges, features, scores, selected,
                               enforce_sufficiency=kind == "sparse")
    measured: dict[str, Any] = dict(raw)
    naive = int(measured["naive_two_hop_nodes"])
    measured["inspection_reduction_vs_naive"] = (
        1.0 - int(measured["nodes_inspected"]) / naive if naive else None)
    measured["end_to_end_seconds_per_wallet"] = (
        perf_counter() - benchmark_start) / len(selected)
    measured["data_source"] = "synthetic"
    measured["set"] = kind
    measured["fresh_process_peak_mib"] = peak_ram_mib()
    output.write_text(json.dumps(measured, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(measured, sort_keys=True), flush=True)


def benchmark(rows: int, output: Path) -> dict[str, Any]:
    """Measure complete build stages in a memory-isolated Docker process."""
    data = BACKEND / "data"
    normalized = data / "normalized"
    analysis = data / "analysis"
    graph = data / "graph"
    stages: dict[str, float] = {}
    peaks: dict[str, float] = {}
    with TemporaryDirectory(dir=data) as temporary:
        working = Path(temporary)
        source = working / "source.csv"
        start = perf_counter()
        write_scale_source(source, rows)
        stages["source_generation"] = perf_counter() - start
        peaks["source_generation"] = peak_ram_mib()
        print(f"scale {rows}: source generated", flush=True)
        source_size = source.stat().st_size
        start = perf_counter()
        ingested = ingest_file(source, normalized, build_correlation=False)
        stages["ingest"] = perf_counter() - start
        print(f"scale {rows}: ingested {ingested['valid_rows']} rows", flush=True)
        peaks["ingest"] = peak_ram_mib()
        if ingested["valid_rows"] != rows or ingested["rejected_rows"]:
            raise RuntimeError("Scale ingestion did not preserve every row")
        start = perf_counter()
        build_correlations(normalized)
        stages["correlation"] = perf_counter() - start
        print(f"scale {rows}: correlation complete", flush=True)
        peaks["correlation"] = peak_ram_mib()
        start = perf_counter()
        patterns = detect_patterns(normalized)
        assignments, profiles = build_entity_clusters(normalized, patterns)
        features = extract_wallet_features(normalized, assignments, profiles,
                                           pattern_membership(patterns))
        stages["training_preparation"] = perf_counter() - start
        peaks["training_preparation"] = peak_ram_mib()
        print(f"scale {rows}: training features prepared", flush=True)
        # Fixed arbitrary hash labels exercise throughput only. No accuracy is reported.
        labels = {wallet: {"label": "suspicious"} for wallet in features["wallet_address"]
                  if int(sha256(wallet.encode()).hexdigest()[:8], 16) % 20 == 0}
        truth = working / "throughput_labels.json"
        truth.write_text(json.dumps({"wallets": labels}), encoding="utf-8")
        model_dir = data / "models" / "phase7_scale"
        model_dir.mkdir(parents=True, exist_ok=True)
        start = perf_counter()
        train_supervised(features, truth, normalized / "transactions.parquet", model_dir)
        stages["training_throughput_only"] = perf_counter() - start
        print(f"scale {rows}: throughput model trained", flush=True)
        peaks["training_throughput_only"] = peak_ram_mib()
        os.environ["NIRIKSHAK_VERIFIED_MODEL_DIR"] = str(model_dir)
        os.environ["NIRIKSHAK_DATA_SOURCE"] = "synthetic"
        os.environ["NIRIKSHAK_EXPLAIN_TOP_K"] = "2000"
        analysis_stages: dict[str, float] = {}
        summary = run_full_analysis(analysis_stages, peaks, peak_ram_mib)
        stages.update(analysis_stages)
        print(f"scale {rows}: analysis published", flush=True)
        start = perf_counter()
        built, graph_stats = build_investigation_graph(force_rebuild=True)
        stages["graph_build"] = perf_counter() - start
        print(f"scale {rows}: graph built", flush=True)
        peaks["graph_build"] = peak_ram_mib()
        del built
        result: dict[str, Any] = {
            "data_source": "synthetic", "benchmark_labels": "arbitrary_hash_throughput_only",
            "runtime": "Docker Linux, network disabled", "rows": rows,
            "wallets": int(summary.wallets_analyzed), "graph_nodes": graph_stats.get("total_nodes"),
            "source_bytes": source_size, "normalized_bytes": _storage_bytes(normalized),
            "analysis_bytes": _storage_bytes(analysis), "graph_bytes": _storage_bytes(graph),
            "stages_seconds": stages, "cumulative_process_peaks_mib": peaks,
            "build_container_peak_mib": _container_peak_mib(),
            **_memory_capacity_mib(),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
        print(f"scale {rows}: build-stage record saved", flush=True)
        return result


def api_and_expansion(rows: int, output: Path) -> dict[str, Any]:
    """Measure API and expansion in a fresh process after build memory is released."""
    result: dict[str, Any] = json.loads(output.read_text(encoding="utf-8"))
    if result["rows"] != rows or "api_latencies" in result:
        raise ValueError("Expected an unfinished build-stage record")
    analysis = BACKEND / "data" / "analysis"
    data = BACKEND / "data"
    os.environ["NIRIKSHAK_VERIFIED_MODEL_DIR"] = str(data / "models" / "phase7_scale")
    with TemporaryDirectory(dir=data) as temporary:
        working = Path(temporary)
        leads = pl.read_parquet(analysis / "investigative_leads.parquet")
        top = leads.sort("rank").row(0, named=True)
        sparse = leads.filter(pl.col("transaction_count") <= 2).sort("wallet_address")
        if sparse.is_empty():
            raise RuntimeError("Scale fixture has no sparse wallet for expansion latency")
        sparse_wallet = sparse["wallet_address"][0]
        wallet = top["wallet_address"]
        alert_id = top["alert_id"]
        with TestClient(app) as client:
            latencies = {
                "alerts_list": _latency(client, "GET", "/api/alerts?limit=50"),
                "alert_detail": _latency(client, "GET", f"/api/alerts/{alert_id}"),
                "graph_subgraph_150": _latency(client, "GET",
                    f"/api/graph/{wallet}/subgraph?hops=2&max_nodes=150"),
                "correlations": _latency(client, "GET", f"/api/correlations/{wallet}"),
                "expansion": _latency(client, "POST", f"/api/investigations/{sparse_wallet}/expand"),
            }
        print(f"scale {rows}: API latencies measured", flush=True)
        expansion_results = {}
        for kind in ("sparse", "dense"):
            result_path = working / f"expansion_{kind}.json"
            subprocess.run([sys.executable, str(Path(__file__).resolve()),
                            "--expand-set", kind, "--output", str(result_path)], check=True)
            expansion_results[kind] = json.loads(result_path.read_text(encoding="utf-8"))
        print(f"scale {rows}: expansion sets measured", flush=True)
        result["api_latencies"] = latencies
        result["expansion_efficiency"] = expansion_results
        result["api_container_peak_mib"] = _container_peak_mib()
        result["container_peak_mib"] = max(
            result["build_container_peak_mib"], result["api_container_peak_mib"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
        print(json.dumps(result, sort_keys=True), flush=True)
        return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int)
    parser.add_argument("--expand-set", choices=("sparse", "dense"))
    parser.add_argument("--api-only", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.expand_set:
        expansion_benchmark(args.expand_set, args.output)
        return
    if args.rows is None or args.rows < 100_000:
        parser.error("Scale benchmark needs at least 100,000 rows")
    if args.api_only:
        api_and_expansion(args.rows, args.output)
    else:
        benchmark(args.rows, args.output)


if __name__ == "__main__":
    main()
