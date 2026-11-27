"""Known-answer entity and feature tests without label access."""

import json
from hashlib import sha256
from pathlib import Path

import numpy as np
import polars as pl
from app.main import app
from app.ml.clustering import (
    build_entity_clusters,
    inferred_change_links,
    similar_entity_suggestions,
)
from app.ml.features import (
    ADDITIONAL_FEATURE_NAMES,
    NUMERICAL_FEATURE_NAMES,
    extract_wallet_features,
)
from app.ml.patterns import PatternEvidence
from app.pipeline.storage import get_parquet_paths
from app.pipeline.streaming import ingest_file
from fastapi.testclient import TestClient


def _entity_fixture(root: Path) -> None:
    paths = get_parquet_paths(root)
    rows = [
        ("normal", "aaaaa"),
        ("normal", "bbbbb"),
        ("mix", "bbbbb"),
        ("mix", "ccccc"),
        ("mix", "ddddd"),
        ("other", "ccccc"),
        ("other", "eeeee"),
        ("follow", "out1"),
    ]
    pl.DataFrame(
        {"txid": [row[0] for row in rows], "wallet_address": [row[1] for row in rows]}
    ).write_parquet(paths["tx_inputs"])
    pl.DataFrame(
        {
            "txid": ["normal", "mix", "other", "follow"],
            "wallet_address": ["out1", "out2", "out3", "out3"],
        }
    ).write_parquet(paths["tx_outputs"])
    addresses = sorted({row[1] for row in rows} | {"out1", "out2", "out3"})
    pl.DataFrame(
        {
            "wallet_address": addresses,
            "total_input_amount": [1.0] * len(addresses),
            "total_output_amount": [0.5] * len(addresses),
            "first_seen": ["2025-01-01T00:00:00Z"] * len(addresses),
            "last_seen": ["2025-01-01T01:00:00Z"] * len(addresses),
        }
    ).write_parquet(paths["wallets"])
    pl.DataFrame(
        {
            "txid": ["normal", "mix", "other", "follow"],
            "ASN": ["AS1", "AS2", "AS3", "AS1"],
            "geo_country": ["US", "GB", "CA", "US"],
        }
    ).write_parquet(paths["network_observations"])


def test_union_find_excludes_coinjoin_and_is_deterministic(tmp_path: Path):
    _entity_fixture(tmp_path)
    coinjoin = PatternEvidence(
        "mix-1",
        "coinjoin",
        ["mix"],
        ["bbbbb", "ccccc", "ddddd"],
        {"min_inputs": 3},
        0.7,
    )
    assignments, profiles = build_entity_clusters(tmp_path, [coinjoin])
    lookup = dict(assignments.select("wallet_address", "entity_cluster_id").iter_rows())
    assert lookup["aaaaa"] == lookup["bbbbb"]
    assert lookup["ccccc"] == lookup["eeeee"]
    assert lookup["bbbbb"] != lookup["ccccc"]
    assert lookup["ddddd"] not in {lookup["bbbbb"], lookup["ccccc"]}
    assert (
        profiles.filter(pl.col("entity_cluster_id") == lookup["aaaaa"])[
            "cluster_size"
        ].item()
        == 2
    )
    again, _ = build_entity_clusters(tmp_path, [coinjoin])
    assert assignments.sort("wallet_address").equals(again.sort("wallet_address"))
    suggestions = similar_entity_suggestions(
        lookup["aaaaa"], assignments, tmp_path, top_n=2
    )
    assert suggestions and all(
        item["evidence_type"] == "inferred" for item in suggestions
    )
    assert suggestions == similar_entity_suggestions(
        lookup["aaaaa"], assignments, tmp_path, top_n=2
    )


def test_known_feature_values_and_ground_truth_isolation(tmp_path: Path, monkeypatch):
    source = tmp_path / "two.ndjson"
    rows = []
    for index, amount in enumerate((1.0, 2.0)):
        rows.append(
            {
                "txid": f"{index + 1:064x}",
                "timestamp": f"2025-01-01T0{index * 2}:00:00Z",
                "src_ip": "198.51.100.1",
                "dst_ip": "192.0.2.1",
                "src_port": 8333,
                "dst_port": 8333,
                "input_addresses": ["walletA"],
                "output_addresses": [f"walletB{index}"],
                "input_amounts": [amount],
                "output_amounts": [amount - 0.1],
                "fee": 0.1,
                "script_type": "P2WPKH" if index == 0 else "P2TR",
                "ASN": "AS1",
            }
        )
    source.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    data = tmp_path / "store"
    assert ingest_file(source, data)["valid_rows"] == 2
    truth = tmp_path / "ground_truth.json"
    truth.write_text('{"secret":"must not read"}', encoding="utf-8")
    original_open = Path.open

    def guarded(path: Path, *args, **kwargs):
        if path.name == "ground_truth.json":
            raise AssertionError("Feature extraction read hidden labels")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    features = extract_wallet_features(data)
    wallet = features.filter(pl.col("wallet_address") == "walletA").row(0, named=True)
    assert wallet["transaction_count"] == 2
    assert wallet["mean_time_gap_seconds"] == 7200
    assert wallet["first_seen_hour"] == 0
    assert wallet["script_type_entropy"] == 1.0
    assert wallet["round_amount_ratio"] == 1.0
    assert wallet["change_output_ratio"] == 0.0
    assert wallet["linked_ip_count"] == 2
    matrix = (
        features.select(NUMERICAL_FEATURE_NAMES + ADDITIONAL_FEATURE_NAMES)
        .to_numpy()
        .astype(float)
    )
    assert np.isfinite(matrix).all()
    digest = sha256(
        json.dumps(
            features.sort("wallet_address").to_dicts(), sort_keys=True, default=str
        ).encode()
    ).hexdigest()
    repeat = extract_wallet_features(data)
    assert (
        digest
        == sha256(
            json.dumps(
                repeat.sort("wallet_address").to_dicts(), sort_keys=True, default=str
            ).encode()
        ).hexdigest()
    )


def test_new_entity_and_pattern_api_bounds():
    with TestClient(app) as client:
        for path in (
            "/api/clusters/entities?limit=0",
            "/api/clusters/entities?offset=-1",
            "/api/clusters/entities/wallet/%27%20OR%201%3D1--",
            "/api/clusters/entities/';DROP%20TABLE%20x;--",
            "/api/clusters/entities/ec-123/similar?top_n=51",
        ):
            response = client.get(path)
            assert response.status_code in (400, 404, 422)
            assert "Traceback" not in response.text and "SELECT " not in response.text
        response = client.get("/api/clusters/entities?limit=2")
        assert response.status_code == 200 and len(response.json()["items"]) == 2
        assert "ground_truth" not in response.text


def test_change_links_are_separate_inferred_evidence():
    links = inferred_change_links()
    assert set(links.columns) == {
        "txid",
        "source_wallet",
        "candidate_change_wallet",
        "confidence",
        "evidence_type",
    }
    assert links["evidence_type"].unique().to_list() == ["inferred"]
