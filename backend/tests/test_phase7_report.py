"""Aggregate report boundary and missing-evaluation behavior."""

import csv
import json
from pathlib import Path

import pytest
from app.graph import builder
from app.graph.large import LargeGraph
from app.graph.queries import find_shortest_path, get_neighborhood_subgraph
from app.main import app
from app.pipeline.correlation import build_correlations
from app.pipeline.streaming import ingest_file
from app.routers import models
from fastapi.testclient import TestClient
from pydantic import ValidationError
from scripts.benchmark_ingest import row as benchmark_row
from scripts.benchmark_phase7 import write_scale_source

from scripts.evaluate import _mean_spread


def test_missing_evaluation_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(models, "DATA_DIR", tmp_path)
    assert models.get_model_metrics().model_dump() == {"status": "not_evaluated"}
    with TestClient(app) as client:
        assert client.get("/api/model/metrics").json() == {"status": "not_evaluated"}


def test_report_schema_requires_sources_and_support() -> None:
    table = {"data_source": "synthetic", "test_wallet_count": 10,
             "test_positive_count": 2,
             "metrics": {"pr_auc": {"value": 0.5, "ci95": [0.2, 0.8]}},
             "calibration_bins": [{"lower": 0.0, "upper": 0.1, "count": 10,
                                    "mean_probability": 0.04,
                                    "mean_probability_ci95": [0.02, 0.06],
                                    "observed_fraction": 0.2,
                                    "observed_fraction_ci95": [0.1, 0.3]}]}
    seed = {"data_source": "synthetic", "seed": 42, "n_transactions": 100,
            "test_positive_count": 2, "tables": {"full": table}}
    body = {"status": "evaluated", "data_source": "synthetic", "methodology": "fixture",
            "profiles": {"normal": {"data_source": "synthetic", "seeds": [seed],
                                    "mean_spread": {}}},
            "sparse": {}, "adversarial_transfer": {}, "label_shuffle": {},
            "expansion_efficiency": {}, "reproducibility": {}, "scale": {},
            "real_public": {}}
    parsed = models.ModelMetricsResponse.model_validate(body)
    assert parsed.profiles["normal"].seeds[0].tables["full"].test_positive_count == 2
    assert parsed.profiles["normal"].seeds[0].tables["full"].calibration_bins[0].count == 10
    del table["test_positive_count"]
    with pytest.raises(ValidationError):
        models.ModelMetricsResponse.model_validate(body)


def test_metrics_route_reads_computed_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(models, "DATA_DIR", tmp_path)
    target = tmp_path / "analysis" / "evaluation_report.json"
    target.parent.mkdir()
    table = {"data_source": "synthetic", "test_wallet_count": 10,
             "test_positive_count": 2,
             "metrics": {"pr_auc": {"value": 0.5, "ci95": [0.2, 0.8]}},
             "calibration_bins": [], "validation_threshold": None}
    body = {"status": "evaluated", "data_source": "synthetic", "methodology": "fixture",
            "profiles": {"normal": {"data_source": "synthetic", "seeds": [{
                "data_source": "synthetic", "seed": 42, "n_transactions": 100,
                "test_positive_count": 2, "tables": {"full": table}}],
                "mean_spread": {}}}, "sparse": {}, "adversarial_transfer": {},
            "label_shuffle": {}, "expansion_efficiency": {}, "reproducibility": {},
            "scale": {}, "real_public": {}}
    target.write_text(json.dumps(body), encoding="utf-8")
    with TestClient(app) as client:
        response = client.get("/api/model/metrics")
    assert response.status_code == 200
    assert response.json()["profiles"]["normal"]["seeds"][0]["tables"]["full"] == table


def test_api_refuses_row_level_label_in_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(models, "DATA_DIR", tmp_path)
    target = tmp_path / "analysis" / "evaluation_report.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"status": "evaluated", "label": "hidden"}), encoding="utf-8")
    with pytest.raises(ValueError, match="row-level"):
        models.get_model_metrics()


def test_scale_ingest_can_time_correlation_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.csv"
    item = benchmark_row(0)
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(item))
        writer.writeheader()
        writer.writerow({key: json.dumps(value) if isinstance(value, list) else value
                         for key, value in item.items()})
    normalized = tmp_path / "normalized"
    assert ingest_file(source, normalized, build_correlation=False)["valid_rows"] == 1
    assert not (normalized / "correlations.parquet").exists()
    build_correlations(normalized)
    assert (normalized / "correlations.parquet").is_file()
    monkeypatch.setattr(builder, "GRAPHML_MAX_NODES", 1)
    _, stats = builder.build_investigation_graph(
        storage_dir=normalized, analysis_dir=tmp_path / "analysis",
        graph_dir=tmp_path / "graph", force_rebuild=True)
    assert stats["graphml_status"] == "omitted_above_memory_safe_export_bound"
    assert (tmp_path / "graph" / "bitcoin_graph.json").is_file()
    assert not (tmp_path / "graph" / "bitcoin_graph.graphml").exists()
    builder.invalidate_graph_cache()


def test_large_graph_keeps_complete_parquet_edges_and_bounded_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.csv"
    item = benchmark_row(0)
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(item))
        writer.writeheader()
        writer.writerow({key: json.dumps(value) if isinstance(value, list) else value
                         for key, value in item.items()})
    normalized = tmp_path / "normalized"
    assert ingest_file(source, normalized)["valid_rows"] == 1
    monkeypatch.setattr(builder, "LARGE_GRAPH_THRESHOLD", 0)
    graph, stats = builder.build_investigation_graph(
        storage_dir=normalized, analysis_dir=tmp_path / "analysis",
        graph_dir=tmp_path / "graph", force_rebuild=True)
    assert isinstance(graph, LargeGraph)
    assert stats["source_dataset_records"] == 1
    assert stats["total_edges"] > 0
    assert (tmp_path / "graph" / "graph_edges.parquet").is_file()
    addresses = item["input_addresses"]
    assert isinstance(addresses, list)
    wallet = str(addresses[0])
    subset = get_neighborhood_subgraph(graph, wallet, hops=2, max_nodes=150)
    assert subset is not None and subset.meta.node_count > 1
    assert graph.node(wallet) is not None
    assert graph.search(wallet, 1).total_matches == 1
    path = find_shortest_path(graph, wallet, "missing", max_hops=2)
    assert not path.found and "capped at 500" in path.disclaimer
    builder.invalidate_graph_cache()
    monkeypatch.setattr(builder, "LARGE_GRAPH_THRESHOLD", 100)
    small_graph, _ = builder.build_investigation_graph(
        storage_dir=normalized, analysis_dir=tmp_path / "analysis",
        graph_dir=tmp_path / "graph", force_rebuild=True)
    assert small_graph.has_node(f"wallet:{wallet}")
    assert not (tmp_path / "graph" / "graph_manifest.json").exists()
    builder.invalidate_graph_cache()


def test_seed_summary_handles_variable_positive_k() -> None:
    seeds = [
        {"tables": {"full": {"metrics": {"pr_auc": {"value": 0.1},
                                            "precision_at_7": {"value": 0.2}}}}},
        {"tables": {"full": {"metrics": {"pr_auc": {"value": 0.3},
                                            "precision_at_9": {"value": 0.4}}}}},
    ]
    summary = _mean_spread(seeds)
    assert summary["full.pr_auc"]["mean"] == pytest.approx(0.2)
    assert summary["full.precision_at_7"]["mean"] == 0.2


def test_api_routes_do_not_read_ground_truth() -> None:
    routers = Path(__file__).resolve().parents[1] / "app" / "routers"
    for source in routers.glob("*.py"):
        body = source.read_text(encoding="utf-8")
        assert "ground_truth.json" not in body
        assert "training_labels(" not in body


def test_scale_source_contains_dense_and_sparse_topology(tmp_path: Path) -> None:
    source = tmp_path / "scale.csv"
    write_scale_source(source, 2001)
    with source.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2001
    assert json.loads(rows[0]["input_addresses"]) == ["sparse-source-0"]
    assert json.loads(rows[1000]["input_addresses"]) == ["dense-hub"]
    assert json.loads(rows[1500]["input_addresses"]) == ["dense-spoke-0"]
