"""Phase 3B split, model integrity, diffusion and scoring fixtures."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from app.ml.propagation import configured_seeds, propagate_risk
from app.ml.supervised import (
    FEATURES,
    attach_feature_time,
    chronological_group_split,
    load_supervised,
    train_supervised,
)


def _config(**overrides):
    config = {
        "hop_decay": 0.5,
        "max_hops": 3,
        "confidence_floor": 0.3,
        "hub_degree_cap": 2,
        "hub_influence_cap": 0.1,
        "direct_weight": 1.0,
        "inferred_weight": 0.55,
        "contextual_weight": 0.2,
    }
    return {**config, **overrides}


def test_propagation_decay_hops_floor_hub_and_determinism():
    wallets = pl.DataFrame({"wallet_address": list("abcdef")})
    edges = pl.DataFrame(
        {
            "source": list("abcde"),
            "target": list("bcdef"),
            "confidence": [1.0, 1.0, 1.0, 0.1, 1.0],
            "evidence_type": ["direct"] * 5,
        }
    )
    result = propagate_risk(wallets, edges, {"a"}, _config())
    values = dict(zip(result["wallet_address"], result["propagated_risk"], strict=True))
    assert values == {"a": 1.0, "b": 0.5, "c": 0.25, "d": 0.125, "e": 0.0, "f": 0.0}
    assert result.filter(pl.col("wallet_address") == "d").row(0, named=True)[
        "contributing_path"
    ] == ["a", "b", "c", "d"]
    assert result.equals(propagate_risk(wallets, edges, {"a"}, _config()))
    hub = pl.DataFrame(
        {
            "source": ["a", "b", "b", "b"],
            "target": ["b", "c", "d", "e"],
            "confidence": [1.0] * 4,
            "evidence_type": ["direct"] * 4,
        }
    )
    capped = propagate_risk(wallets, hub, {"a"}, _config())
    assert capped.filter(pl.col("wallet_address") == "c")[
        "propagated_risk"
    ].item() == pytest.approx(0.025)


def _training_fixture(tmp_path: Path):
    rng = np.random.default_rng(42)
    n = 300
    labels = rng.random(n) < 0.2
    frame: dict[str, Any] = {
        "wallet_address": [f"w{i:03d}" for i in range(n)],
        "entity_cluster_id": [f"c{i:03d}" for i in range(n)],
        "first_seen": [
            f"2025-01-{i // 24 + 1:02d}T{i % 24:02d}:00:00Z" for i in range(n)
        ],
        "last_seen": [
            f"2025-01-{i // 24 + 1:02d}T{i % 24:02d}:00:00Z" for i in range(n)
        ],
    }
    for name in FEATURES:
        frame[name] = rng.normal(size=n)
    frame[FEATURES[0]] = labels.astype(float) * 5 + rng.normal(size=n)
    table = pl.DataFrame(frame)
    truth = tmp_path / "ground_truth.json"
    truth.write_text(
        json.dumps(
            {
                "wallets": {
                    f"w{i:03d}": {"label": "suspicious"} for i in range(n) if labels[i]
                }
            }
        )
    )
    data = tmp_path / "transactions.parquet"
    table.select("wallet_address").write_parquet(data)
    return table, truth, data


def test_group_time_split_shuffle_and_tamper(tmp_path: Path):
    frame, truth, data = _training_fixture(tmp_path)
    split = chronological_group_split(frame)
    groups = split.group_by("entity_cluster_id").agg(pl.col("split").n_unique())
    assert groups["split"].max() == 1
    train_end = split.filter(pl.col("split") == "train")["last_seen"].max()
    validation_start = split.filter(pl.col("split") == "validation")["first_seen"].min()
    validation_end = split.filter(pl.col("split") == "validation")["last_seen"].max()
    test_start = split.filter(pl.col("split") == "test")["first_seen"].min()
    assert str(train_end) < str(validation_start) and str(validation_end) < str(
        test_start
    )
    card = train_supervised(frame, truth, data, tmp_path / "models")
    assert card["test_metrics"]["roc_auc"] > 0.8
    assert card["splits"]["train"]["clusters"] > 0
    seed_wallets = set(load_supervised(tmp_path / "models")["training_seeds"])
    training_wallets = set(split.filter(pl.col("split") == "train")["wallet_address"])
    assert seed_wallets and seed_wallets <= training_wallets
    truth_wallets = set(json.loads(truth.read_text())["wallets"])
    assert seed_wallets <= truth_wallets
    controls = [
        train_supervised(
            frame, truth, data, tmp_path / "models", seed=seed, shuffled=True
        )
        for seed in range(42, 52)
    ]
    mean_auc = sum(item["test_metrics"]["roc_auc"] for item in controls) / len(controls)
    assert 0.4 <= mean_auc <= 0.6
    artifact = tmp_path / "models" / "supervised_model.joblib"
    with artifact.open("ab") as output:
        output.write(b"tamper")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_supervised(tmp_path / "models")


def test_training_label_access_isolated():
    backend_root = Path(__file__).resolve().parents[1]
    readers = [
        p
        for p in (backend_root / "app").rglob("*.py")
        if "ground_truth.json" in p.read_text(encoding="utf-8")
    ]
    assert readers == []
    script_readers = [
        p.name
        for p in (backend_root / "scripts").glob("*.py")
        if 'read_text(' in p.read_text(encoding="utf-8")
        and "ground_truth.json" in p.read_text(encoding="utf-8")
    ]
    assert set(script_readers) <= {"train_phase3b.py", "verify_phase4.py"}


def test_missing_seed_watch_list_uses_fallback(tmp_path: Path):
    assert configured_seeds(tmp_path / "missing.json") == set()


def test_supervised_feature_inputs_exclude_future_dependent_aggregates():
    forbidden = {
        "fee_rate_z_score",
        "entity_cluster_size",
        "entity_cluster_volume",
        "shared_asn_neighbor_count",
        "inferred_link_count",
        "pattern_peeling",
        "pattern_coinjoin",
        "pattern_fanin",
        "pattern_fanout",
        "pattern_multihop",
        "pattern_burst",
    }
    assert forbidden.isdisjoint(FEATURES)
    assert {"linked_ip_count", "direct_link_count"} <= set(FEATURES)


def test_correlation_observation_extends_feature_time(tmp_path: Path):
    frame, _, data = _training_fixture(tmp_path)
    pl.DataFrame(
        {
            "wallet_address": ["w000"],
            "observation_timestamp": ["2025-01-20T00:00:00Z"],
        }
    ).write_parquet(tmp_path / "correlations.parquet")
    timed = attach_feature_time(frame, data)
    row = timed.filter(pl.col("wallet_address") == "w000").row(0, named=True)
    assert row["feature_time"] == "2025-01-20T00:00:00.000000000Z"
    assert row["feature_time"] > row["last_seen"].replace("+00:00", "Z")
