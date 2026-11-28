"""Known-answer fixtures for bounded correlation rules and the HTTP filter."""

import hashlib
import json
import re
from pathlib import Path

import polars as pl
import pytest
from app.main import app
from app.pipeline import correlation
from app.pipeline.storage import get_parquet_paths
from app.routers import correlations
from fastapi.testclient import TestClient


def fixture(root: Path, wallets: int) -> dict[str, Path]:
    paths = get_parquet_paths(root)
    tx = pl.DataFrame(
        {
            "txid": [f"tx-{i}" for i in range(wallets)],
            "timestamp": [f"2025-01-01T00:00:{i:02d}Z" for i in range(wallets)],
            "wallet_address": [f"w{i}" for i in range(wallets)],
        }
    )
    tx.write_parquet(paths["transactions"])
    tx.write_parquet(paths["tx_inputs"])
    tx.clear().write_parquet(paths["tx_outputs"])
    tx.with_columns(
        pl.lit("192.0.2.1").alias("src_ip"),
        pl.lit("198.51.100.2").alias("dst_ip"),
        pl.lit("AS1").alias("ASN"),
        pl.lit("secret-scenario-42").alias("label"),
        pl.lit(8333).alias("src_port"),
        pl.lit(443).alias("dst_port"),
    ).write_parquet(paths["network_observations"])
    return paths


@pytest.mark.parametrize(("wallets", "expected"), [(2, 2), (3, 2), (4, 0)])
def test_threshold_and_star_budget(tmp_path, monkeypatch, wallets, expected, caplog):
    paths = fixture(tmp_path, wallets)
    monkeypatch.setattr(
        correlation,
        "correlation_limits",
        lambda: {
            "ip_hub_wallets": 3,
            "asn_hub_wallets": 3,
            "star_edges": 2,
            "time_candidates": 2,
        },
    )
    with caplog.at_level("INFO"):
        correlation.build_correlations(tmp_path)
    links = pl.read_parquet(paths["correlations"])
    for rule, target in [("shared_ip", "192.0.2.1"), ("shared_asn", "AS1")]:
        spokes = links.filter(
            (pl.col("rule_name") == rule) & (pl.col("target_id") == target)
        )
        assert sorted(spokes["wallet_address"]) == [
            f"w{i}" for i in range(wallets - expected, wallets)
        ]
    direct = links.filter(
        (pl.col("rule_name") == "txid_join") & (pl.col("target_id") == "192.0.2.1")
    )
    assert (
        direct["confidence"].cast(pl.Float64).to_list()
        == [0.475 if wallets > 3 else 0.95] * wallets
    )
    assert ("COMMON_INFRASTRUCTURE" in direct["caveat"]) == (wallets > 3)
    assert f"'shared_ip': {2 * (wallets - expected)}" in caplog.text


def test_ambiguity_first_relay_and_hash(tmp_path, caplog):
    caplog.set_level("INFO")
    paths = fixture(tmp_path, 5)
    obs = pl.read_parquet(paths["network_observations"])
    extra = obs.tail(1).with_columns(pl.lit("203.0.113.7").alias("src_ip"))
    late = extra.with_columns(pl.lit("2025-01-01T00:00:08Z").alias("timestamp"))
    missing = extra.with_columns(pl.lit(None, dtype=pl.String).alias("txid"))
    pl.concat([late, missing, obs.reverse()]).write_parquet(
        paths["network_observations"]
    )
    correlation.build_correlations(tmp_path)
    assert "'asof_window': 6" in caplog.text
    path = paths["correlations"]
    links = pl.read_parquet(path)
    candidates = links.filter(
        (pl.col("rule_name") == "asof_window") & (pl.col("target_id") == "203.0.113.7")
    )
    assert candidates["txid"].to_list() == ["tx-2", "tx-3", "tx-4"]
    assert set(candidates["caveat"]) == {"MANY_CANDIDATES"}
    relays = links.filter(pl.col("rule_name") == "first_seen_relay")
    assert relays.height == 5 and set(relays["target_id"]) == {"192.0.2.1"}
    assert set(relays["confidence"].cast(pl.Float64)) == {0.3}
    keys = [
        "wallet_address",
        "target_type",
        "target_id",
        "txid",
        "rule_name",
        "observation_timestamp",
    ]
    assert links.select(keys).equals(links.sort(keys).select(keys))
    digest = hashlib.sha256(path.read_bytes()).digest()
    correlation.build_correlations(tmp_path)
    assert hashlib.sha256(path.read_bytes()).digest() == digest


def test_malformed_and_empty(tmp_path):
    paths = fixture(tmp_path, 2)
    obs = pl.read_parquet(paths["network_observations"]).with_columns(
        pl.lit("999.0.0.1").alias("src_ip"), pl.lit(65536).alias("dst_port")
    )
    obs.write_parquet(paths["network_observations"])
    assert correlation.build_correlations(tmp_path) == 0
    for name in ("transactions", "tx_inputs", "tx_outputs", "network_observations"):
        pl.read_parquet(paths[name]).clear().write_parquet(paths[name])
    assert correlation.build_correlations(tmp_path) == 0
    assert pl.read_parquet(paths["correlations"]).is_empty()


def test_api_filters_and_output_text(tmp_path, monkeypatch):
    paths = fixture(tmp_path, 3)
    (tmp_path / "ground_truth.json").write_text('{"scenario":"secret-scenario-42"}')
    correlation.build_correlations(tmp_path)
    monkeypatch.setattr(correlations, "get_parquet_paths", lambda: paths)
    path = paths["correlations"]
    digest = hashlib.sha256(path.read_bytes()).digest()
    text = pl.read_parquet(path).write_json().lower()
    with TestClient(app) as client:
        url = "/api/correlations/w0"
        valid = client.get(url, params={"txid": "tx-0"}).json()
        assert valid["total"] == len(valid["links"]) > 0
        assert client.get(url, params={"txid": "tx-1"}).json()["total"] == 0
        collection = "/api/correlations"
        evidence = client.get(collection, params={"txid": "tx-0"}).json()
        assert evidence["links"] == valid["links"]
        text += json.dumps([valid, evidence]).lower()
        assert client.get(collection).status_code == 422
        assert client.get(collection, params={"txid": "x" * 257}).status_code == 422
        for payload in ("' OR '1'='1", "x'; DROP TABLE correlations; --", "%00"):
            assert client.get(url, params={"txid": payload}).json()["total"] == 0
            assert client.get(collection, params={"txid": payload}).json()["total"] == 0
            for param in ("limit", "offset"):
                assert (
                    client.get(
                        collection, params={"txid": "tx-0", param: payload}
                    ).status_code
                    == 422
                )
                assert client.get(url, params={param: payload}).status_code == 422
        for param, value in [
            ("offset", -1),
            ("offset", 1000001),
            ("limit", 0),
            ("limit", 201),
            ("txid", "a" * 257),
            ("txid", ""),
        ]:
            assert client.get(url, params={param: value}).status_code == 422
    assert hashlib.sha256(path.read_bytes()).digest() == digest
    assert "secret-scenario-42" not in text and '"label"' not in text
    assert not re.search(r"\b(owner|owns|belongs to|criminal)\b", text)
