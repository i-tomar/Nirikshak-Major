"""Known-answer tests for sparse evidence, without public or hidden labels in APIs."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from app.main import app
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.sparse import (
    DNA_COMPONENTS,
    build_dna_table,
    counterfactual_check,
    expand_evidence,
    fit_pattern_centroids,
    load_dna_centroids,
    next_best_actions,
    sparse_config,
    transaction_dna,
)
from app.ml.sparse_service import cached_expansion, expand_wallet
from app.ml.supervised import chronological_group_split
from fastapi.testclient import TestClient
from scripts.sparse_eval import precision_recall_at_k


def _tx(wallet: str = "wallet-one") -> dict[str, object]:
    return {"txid": "tx-1", "timestamp": datetime(2025, 1, 1, 12, tzinfo=UTC),
            "input_addresses": [wallet], "output_addresses": ["wallet-two"],
            "input_amounts": [1.0], "output_amounts": [0.8],
            "fee": 0.001, "script_type": "P2WPKH"}


def _edge(source: str, target: str, contribution_type: str = "direct",
          confidence: float = 1.0, identifier: str | None = None) -> dict[str, object]:
    return {"source": source, "target": target, "evidence_type": contribution_type,
            "confidence": confidence, "evidence_id": identifier or f"edge:{source}:{target}",
            "shared_infrastructure": contribution_type != "direct"}


def _settings() -> dict[str, object]:
    return sparse_config()


def test_one_transaction_dna_and_train_only_centroids():
    transaction = _tx()
    population = {name: [0.0, 1.0] for name in DNA_COMPONENTS}
    dna = transaction_dna([transaction], wallet="wallet-one", population=population)
    assert dna["vector"]["script_p2wpkh"] == 1.0
    assert dna["vector"]["input_count"] == 1.0
    assert dna["vector"]["output_count"] == 1.0
    assert dna["vector"]["burst_proximity_hours"] == 1.0
    assert dna["percentiles"]["script_p2wpkh"] == 1.0
    assert dna["nearest_pattern"] is None
    assert dna == transaction_dna([transaction], wallet="wallet-one", population=population)
    training = {"wallet-one": dna["vector"]}
    test_vector = {name: 100.0 for name in DNA_COMPONENTS}
    training["wallet-test"] = test_vector
    centroids = fit_pattern_centroids(training, {"wallet-one"},
                                      {"wallet-one": "peeling", "wallet-test": "peeling"})
    assert centroids["peeling"] == list(dna["vector"].values())
    assert fit_pattern_centroids(training, {"wallet-one"},
                                 {"wallet-one": "peeling", "wallet-test": "coinjoin"}) == centroids


def test_centroid_hash_refusal_and_grouped_time_split(tmp_path: Path):
    model = tmp_path / "models"
    model.mkdir()
    source = tmp_path / "transactions.parquet"
    source.write_bytes(b"fixture-data")
    artifact = model / "supervised_model.joblib"
    artifact.write_bytes(b"fixture-model")
    centroids = model / "dna_centroids.json"
    centroids.write_text(json.dumps({"peeling": [0.0] * len(DNA_COMPONENTS)}), encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    model_hash = digest(artifact)
    (model / "model_card.json").write_text(json.dumps({"model_file_sha256": model_hash}), encoding="utf-8")
    (model / "dna_centroid_card.json").write_text(json.dumps({
        "components": list(DNA_COMPONENTS), "data_sha256": digest(source),
        "model_file_sha256": model_hash, "centroid_file_sha256": digest(centroids),
    }), encoding="utf-8")
    assert "peeling" in load_dna_centroids(model, source)
    centroids.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="provenance mismatch"):
        load_dna_centroids(model, source)
    rows = pl.DataFrame({"entity_cluster_id": [f"c{i}" for i in range(10)],
                         "feature_time": [f"2025-01-{i+1:02d}" for i in range(10)]})
    split = chronological_group_split(rows, train_fraction=0.4, validation_fraction=0.2)
    assert split.group_by("entity_cluster_id").agg(pl.col("split").n_unique())["split"].max() == 1
    assert split.group_by("split").len().sort("split")["len"].to_list() == [4, 4, 2]


def test_config_validation_and_expansion_limits(tmp_path: Path):
    settings = _settings()
    assert settings["max_hops"] == 2 and settings["max_nodes"] == 150
    bad = {**settings, "max_nodes": 151}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        sparse_config(path)
    path.write_text(json.dumps({**settings, "hub_degree_cap": 33}), encoding="utf-8")
    with pytest.raises(ValueError):
        sparse_config(path)
    edges = [_edge("wallet-one", "wallet-two"), _edge("wallet-two", "wallet-three"),
             _edge("wallet-three", "wallet-four")]
    priorities = {name: 100.0 for name in ("wallet-two", "wallet-three", "wallet-four")}
    one = expand_evidence("wallet-one", edges, priorities, 10, max_hops=1,
                          epsilon=0, config=settings)
    assert [item["wallet"] for item in one["added_neighbors"]] == ["wallet-two"]
    two = expand_evidence("wallet-one", edges, priorities, 10, max_hops=2,
                          epsilon=0, config=settings)
    assert [item["wallet"] for item in two["added_neighbors"]] == ["wallet-two", "wallet-three"]
    assert "wallet-four" not in [item["wallet"] for item in two["added_neighbors"]]
    limited = expand_evidence("wallet-one", edges, priorities, 10, max_nodes=1,
                              epsilon=0, config=settings)
    assert limited["stop_reason"] == "node_budget"
    assert limited["nodes_inspected"] == 1
    assert limited["expansion_efficiency"] == 1.0


def test_epsilon_hub_and_naive_comparison():
    settings = _settings()
    edges = [_edge("root", "hub")] + [_edge("hub", f"leaf-{i}") for i in range(40)]
    priorities = {"hub": 100.0, **{f"leaf-{i}": 100.0 for i in range(40)}}
    result = expand_evidence("root", edges, priorities, 0, epsilon=0, config=settings)
    naive_two_hop = 1 + 40
    assert result["nodes_inspected"] < naive_two_hop
    assert [item["wallet"] for item in result["added_neighbors"]] == ["hub"]
    small = expand_evidence("root", [_edge("root", "weak", confidence=0.01)],
                            {"weak": 1.0}, 0, epsilon=0.5, config=settings)
    assert small["stop_reason"] == "epsilon"
    assert small["useful_evidence_items_found"] == 0
    assert small["expansion_efficiency"] == 0.0


def test_counterfactual_fragile_and_redundant():
    whole = [{"edge_id": "single", "priority_contribution": 80.0}]
    fragile = counterfactual_check(0, whole)
    assert fragile["fragile"] and fragile["removals"][0]["delta"] == 80.0
    assert fragile["all_top_k_without"] == 0
    redundant = counterfactual_check(50, [
        {"edge_id": f"item-{i}", "priority_contribution": 5.0} for i in range(3)
    ])
    assert not redundant["fragile"]
    assert redundant["all_top_k_delta"] == 15.0
    assert redundant == counterfactual_check(50, list(reversed([
        {"edge_id": f"item-{i}", "priority_contribution": 5.0} for i in range(3)
    ])))


def test_actions_only_when_triggered_and_wording():
    empty = next_best_actions("wallet-one", {}, {"added_neighbors": []},
                              fragile=False, low_sufficiency=False)
    assert empty == []
    ledger = {"behavioural": [{"id": "behaviour:one", "source_txids": ["tx-1"]}],
              "structural": [{"id": "structure:cluster", "reference": "cluster:common_input"}],
              "network_contextual": [{"id": "network:asn", "reference": "correlation:shared_asn"}]}
    actions = next_best_actions("wallet-one", ledger,
                                {"added_neighbors": [{"edge_id": "edge:one"}]},
                                fragile=True, low_sufficiency=True)
    assert len(actions) == 5
    text = json.dumps(actions).lower()
    assert not any(word in text for word in (
        "owned by", "owns", "belongs to", "criminal", "guilty", "proof", "court",
        "arrest", "identify the owner",
    ))
    assert all(item["evidence_item_id"] for item in actions)


def test_sparse_evaluation_hook_known_answer_and_zero_support():
    scores = {"a": 0.9, "b": 0.8, "c": 0.1}
    result = precision_recall_at_k(scores, {"a", "b", "c"}, {"b", "c"}, 2)
    assert result["precision_at_k"] == 0.5
    assert result["recall_at_k"] == 0.5
    assert precision_recall_at_k(scores, {"a", "b"}, set(), 1)["recall_at_k"] is None


def _service_fixture(tmp_path: Path) -> tuple[Path, Path, str]:
    wallet = "wallet-one"
    analysis = tmp_path / "analysis"
    normalized = tmp_path / "normalized"
    analysis.mkdir()
    normalized.mkdir()
    transaction = _tx(wallet)
    pl.DataFrame([transaction]).write_parquet(normalized / "transactions.parquet")
    dna = build_dna_table(normalized / "transactions.parquet")
    dna.write_parquet(analysis / "wallet_dna.parquet")
    feature: dict[str, Any] = {name: 0.0 for name in NUMERICAL_FEATURE_NAMES}
    feature.update({"wallet_address": wallet, "transaction_count": 1.0,
                    "network_observation_count": 0.0,
                    "last_seen": "2025-01-01T12:00:00+00:00"})
    pl.DataFrame([feature]).write_parquet(analysis / "wallet_features.parquet")
    lead = {**feature, "priority_score": 20.0, "priority_tier": "LOW",
            "dataset_sha256": "a" * 64, "model_version": "3b-1", "run_id": "run-one",
            "data_source": "synthetic", "correlation_rule_version": "2b-1"}
    pl.DataFrame([lead, {**lead, "wallet_address": "wallet-two", "priority_score": 80.0}])\
        .write_parquet(analysis / "investigative_leads.parquet")
    pl.DataFrame([_edge(wallet, "wallet-two")]).write_parquet(analysis / "sparse_edges.parquet")
    return analysis, normalized, wallet


def test_seeded_sparse_wallet_end_to_end_api_and_injection(tmp_path: Path, monkeypatch):
    analysis, normalized, wallet = _service_fixture(tmp_path)
    from app.routers import investigations

    monkeypatch.setattr(investigations, "expand_wallet", lambda w, req: expand_wallet(
        w, req, analysis_dir=analysis, normalized_dir=normalized))
    monkeypatch.setattr(investigations, "cached_expansion", lambda w: cached_expansion(
        w, analysis_dir=analysis))
    with TestClient(app) as client:
        payload = client.post(f"/api/investigations/{wallet}/expand", json={"epsilon": 0})
        assert payload.status_code == 200, payload.text
        body = payload.json()
        assert body["sufficiency_before"]["label"] == "LOW"
        assert body["expansion_log"]["added_neighbors"][0]["wallet"] == "wallet-two"
        assert body["counterfactual"]["removals"]
        assert body["next_best_actions"]
        assert body["new_priority"] >= body["previous_priority"]
        assert client.get(f"/api/investigations/{wallet}/expand").json() == body
        repeat = client.post(f"/api/investigations/{wallet}/expand", json={"epsilon": 0})
        assert hashlib.sha256(repeat.content).hexdigest() == hashlib.sha256(payload.content).hexdigest()
        assert not any(label in payload.text.lower() for label in (
            "ground_truth", "scenario", "suspicious", "cluster_rapid_multihop",
        ))
        generated = json.dumps(body).lower()
        assert not any(word in generated for word in (
            "owned by", "owns", "belongs to", "criminal", "guilty", "proof", "court",
        ))
        assert client.post("/api/investigations/unknown-wallet/expand", json={}).status_code == 404
        assert client.get("/api/investigations/unknown-wallet/expand").status_code == 404
        for identifier in ("' OR 1=1 --", "../secret", "x" * 129):
            response = client.post("/api/investigations/" + identifier + "/expand", json={})
            assert response.status_code in {404, 422}
            assert "secret" not in response.text
        for invalid in ({"max_nodes": 151}, {"max_hops": 3}, {"epsilon": 1.1},
                        {"max_nodes": "1 OR 1=1"}, {"unexpected": "value"}):
            response = client.post(f"/api/investigations/{wallet}/expand", json=invalid)
            assert response.status_code == 422
            assert "Internal server" not in response.text
