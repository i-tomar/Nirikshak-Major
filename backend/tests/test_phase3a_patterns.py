"""Hand-built detector answers and public API safety."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
from app.main import app
from app.ml.patterns import detect_patterns
from app.pipeline.storage import get_parquet_paths
from app.pipeline.streaming import ingest_file
from fastapi.testclient import TestClient
from scripts.generate_dataset import SyntheticBitcoinGenerator, export_dataset


def _tx(
    index: int,
    inputs: list[str],
    outputs: list[str],
    amounts: list[float],
    seconds: int,
) -> dict[str, object]:
    return {
        "txid": f"{index:064x}",
        "timestamp": (
            datetime(2025, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
        ).isoformat(),
        "input_addresses": inputs,
        "output_addresses": outputs,
        "input_amounts": [sum(amounts) + 0.001] * len(inputs),
        "output_amounts": amounts,
        "input_count": len(inputs),
        "output_count": len(outputs),
        "total_output_amount": sum(amounts),
        "src_ip": "198.51.100.1",
    }


def _fixture(root: Path) -> None:
    rows = []
    for hop in range(4):
        rows.append(
            _tx(
                1 + hop,
                [f"p{hop}"],
                [f"pay{hop}", f"p{hop + 1}"],
                [1.0, 20.0 - hop],
                hop * 120,
            )
        )
    for hop in range(3):
        rows.append(
            _tx(
                10 + hop,
                [f"short{hop}"],
                [f"sout{hop}", f"short{hop + 1}"],
                [1.0, 20.0 - hop],
                1000 + hop * 120,
            )
        )
    rows.append(_tx(20, ["flat"], ["flatpay", "flatnext"], [5.0, 5.0], 2000))
    rows.append(_tx(21, ["late"], ["latepay", "latenext"], [1.0, 20.0], 3000))
    rows.append(_tx(22, ["latenext"], ["latepay2", "latenext2"], [1.0, 19.0], 8000))
    rows.append(
        _tx(30, ["ci1", "ci2", "ci3"], ["co1", "co2", "co3"], [0.9, 0.9, 0.9], 2500)
    )
    rows.append(
        _tx(31, ["bi1", "bi2", "bi3"], ["bo1", "bo2", "bo3"], [0.8, 0.9, 1.0], 2600)
    )
    for i in range(5):
        rows.append(_tx(40 + i, [f"fi{i}"], ["sink"], [1.0], 9000 + i * 20))
        rows.append(_tx(50 + i, ["source"], [f"fo{i}"], [1.0], 10000 + i * 20))
    for i in range(8):
        row = _tx(60 + i, [f"burst{i}"], [f"dest{i}"], [1.0], 11000 + i * 10)
        row["src_ip"] = "203.0.113.8"
        rows.append(row)
    for i in range(3):
        rows.append(_tx(70 + i, [f"hop{i}"], [f"hop{i + 1}"], [1.0], 12000 + i * 20))
    pl.DataFrame(rows).write_parquet(get_parquet_paths(root)["transactions"])


def test_hand_built_pattern_positives_and_near_misses(tmp_path: Path):
    _fixture(tmp_path)
    patterns = detect_patterns(tmp_path)
    kinds = {item.pattern_type for item in patterns}
    assert {"peeling", "coinjoin", "fanin", "fanout", "multihop", "burst"} <= kinds
    peeling = [item for item in patterns if item.pattern_type == "peeling"]
    assert any(
        {f"{i:064x}" for i in range(1, 5)} <= set(item.member_txids) for item in peeling
    )
    assert all(f"{10:064x}" not in item.member_txids for item in peeling)
    assert all(f"{20:064x}" not in item.member_txids for item in peeling)
    assert all(f"{22:064x}" not in item.member_txids for item in peeling)
    coinjoins = [item for item in patterns if item.pattern_type == "coinjoin"]
    assert any(f"{30:064x}" in item.member_txids for item in coinjoins)
    assert all(f"{31:064x}" not in item.member_txids for item in coinjoins)
    assert all(
        0 <= item.confidence <= 1 and item.parameters and item.member_addresses
        for item in patterns
    )
    assert [item.pattern_id for item in patterns] == [
        item.pattern_id for item in detect_patterns(tmp_path)
    ]


def test_pattern_api_bounds_and_no_hidden_labels(tmp_path: Path, monkeypatch):
    _fixture(tmp_path)
    import app.routers.patterns as route

    output = tmp_path / "patterns.parquet"
    found = detect_patterns(tmp_path)
    pl.DataFrame(
        [
            {
                "pattern_id": item.pattern_id,
                "pattern_type": item.pattern_type,
                "member_txids": item.member_txids,
                "member_addresses": item.member_addresses,
                "parameters_json": json.dumps(item.parameters),
                "confidence": item.confidence,
                "evidence_type": item.evidence_type,
                "chain_length": item.chain_length,
                "total_peeled": item.total_peeled,
            }
            for item in found
        ]
    ).write_parquet(output)
    monkeypatch.setattr(route, "PATTERNS_PATH", output)
    with TestClient(app) as client:
        good = client.get("/api/patterns?type=peeling&limit=1")
        assert good.status_code == 200 and len(good.json()["items"]) == 1
        for query in (
            "type=' OR 1=1 --",
            "limit=0",
            "limit=201",
            "offset=-1",
            "offset='; DROP TABLE x; --",
        ):
            response = client.get("/api/patterns?" + query)
            assert response.status_code == 422
            assert "Traceback" not in response.text and "SELECT " not in response.text
        assert "ground_truth" not in good.text
        assert "ransomware" not in good.text


def test_seeded_generator_pattern_recall_stays_backend_only(tmp_path: Path):
    transactions, ground_truth = SyntheticBitcoinGenerator(
        num_tx=1000, seed=42, profile="normal"
    ).generate()
    export_dataset(transactions, ground_truth, tmp_path, "csv")
    source = tmp_path / "demo_transactions.csv"
    assert ingest_file(source, tmp_path / "normalized")["valid_rows"] == len(
        transactions
    )
    found = detect_patterns(tmp_path / "normalized")
    mapping = {
        "peeling": "peeling_chain",
        "coinjoin": "coinjoin_like",
        "fanin": "fan_in_consolidation",
    }
    for kind, label in mapping.items():
        expected = {
            txid
            for txid, metadata in ground_truth["transactions"].items()
            if metadata["anomaly_type"] == label
        }
        detected = {
            txid
            for item in found
            if item.pattern_type == kind
            for txid in item.member_txids
        }
        recall = len(expected & detected) / len(expected)
        print(
            f"{kind} detector recall: {len(expected & detected)}/{len(expected)} = {recall:.3f}"
        )
        assert recall > 0
