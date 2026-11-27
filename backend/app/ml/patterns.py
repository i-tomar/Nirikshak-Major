"""Deterministic transaction-pattern evidence from normalized Parquet."""

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import duckdb
import polars as pl
from app.pipeline.storage import get_parquet_paths

PATTERN_TYPES = ("peeling", "coinjoin", "fanin", "fanout", "multihop", "burst")
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "patterns.json"


@dataclass(frozen=True)
class PatternEvidence:
    """One inferred lead with observable members and rule parameters."""

    pattern_id: str
    pattern_type: str
    member_txids: list[str]
    member_addresses: list[str]
    parameters: dict[str, int | float]
    confidence: float
    evidence_type: str = "inferred"
    chain_length: int | None = None
    total_peeled: float | None = None


def load_thresholds(path: Path = CONFIG_PATH) -> dict[str, int | float]:
    """Load local, bounded detector parameters."""
    values: dict[str, int | float] = json.loads(path.read_text(encoding="utf-8"))
    if not 2 <= values["peeling_min_length"] <= 100:
        raise ValueError("Invalid peeling length")
    if not 0.5 <= values["peeling_dominant_ratio"] < 1:
        raise ValueError("Invalid peeling dominance")
    if any(
        value < 1 or value > 86400
        for name, value in values.items()
        if name != "peeling_dominant_ratio"
    ):
        raise ValueError("Invalid pattern threshold")
    return values


def _make(
    kind: str,
    txids: list[str],
    addresses: list[str],
    parameters: dict[str, int | float],
    confidence: float,
    peeled: float | None = None,
) -> PatternEvidence:
    txids = sorted(set(txids))
    digest = sha256((kind + "|" + "|".join(txids)).encode()).hexdigest()[:16]
    return PatternEvidence(
        f"{kind}-{digest}",
        kind,
        txids,
        sorted(set(addresses)),
        parameters,
        min(0.95, max(0.0, confidence)),
        chain_length=len(txids) if kind == "peeling" else None,
        total_peeled=round(peeled, 8) if peeled is not None else None,
    )


def _chains(
    rows: list[tuple[str, str, str, str, float]],
    kind: str,
    min_length: int,
    max_gap: int,
    parameters: dict[str, int | float],
) -> list[PatternEvidence]:
    """Follow SQL-filtered candidate edges in deterministic time order."""
    by_input: dict[str, list[tuple[str, str, str, str, float]]] = {}
    for row in rows:
        by_input.setdefault(row[2], []).append(row)
    for values in by_input.values():
        values.sort(key=lambda row: (row[1], row[0]))
    found: list[PatternEvidence] = []
    consumed: set[str] = set()
    for start in sorted(rows, key=lambda row: (row[1], row[0])):
        if start[0] in consumed:
            continue
        chain = [start]
        seen = {start[0]}
        while True:
            last = chain[-1]
            candidates = [
                row
                for row in by_input.get(last[3], [])
                if row[0] not in seen
                and 0
                < (
                    datetime.fromisoformat(row[1]) - datetime.fromisoformat(last[1])
                ).total_seconds()
                <= max_gap
            ]
            if not candidates:
                break
            chosen = candidates[0]
            chain.append(chosen)
            seen.add(chosen[0])
        if len(chain) >= min_length:
            consumed.update(seen)
            found.append(
                _make(
                    kind,
                    [row[0] for row in chain],
                    [address for row in chain for address in (row[2], row[3])],
                    parameters,
                    min(0.95, 0.5 + 0.07 * len(chain)),
                    sum(row[4] for row in chain) if kind == "peeling" else None,
                )
            )
    return found


def detect_patterns(
    storage_dir: Path | None = None, config_path: Path = CONFIG_PATH
) -> list[PatternEvidence]:
    """Run all six bounded detectors; only candidate rows leave DuckDB."""
    limits = load_thresholds(config_path)
    source = get_parquet_paths(storage_dir)["transactions"]
    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(source)).create_view("tx")
        evidence: list[PatternEvidence] = []
        peeling = db.execute(
            """
            SELECT txid,timestamp,input_addresses[1],
              CASE WHEN output_amounts[1]>=output_amounts[2] THEN output_addresses[1] ELSE output_addresses[2] END,
              least(output_amounts[1],output_amounts[2])
            FROM tx WHERE input_count=1 AND output_count=2
              AND greatest(output_amounts[1],output_amounts[2])/nullif(total_output_amount,0)>=?
        """,
            [limits["peeling_dominant_ratio"]],
        ).fetchall()
        evidence.extend(
            _chains(
                peeling,
                "peeling",
                int(limits["peeling_min_length"]),
                int(limits["peeling_max_gap_seconds"]),
                {
                    "min_length": limits["peeling_min_length"],
                    "dominant_ratio": limits["peeling_dominant_ratio"],
                    "max_gap_seconds": limits["peeling_max_gap_seconds"],
                },
            )
        )
        coinjoins = db.execute(
            """
            SELECT txid,input_addresses,output_addresses,output_amounts FROM tx
            WHERE input_count>=? AND output_count>=?
              AND len(list_distinct(input_addresses))>=?
              AND output_count-len(list_distinct(list_transform(output_amounts, lambda x: round(x,8))))>=?-1
        """,
            [
                limits["coinjoin_min_inputs"],
                limits["coinjoin_min_outputs"],
                limits["coinjoin_min_inputs"],
                limits["coinjoin_equal_outputs"],
            ],
        ).fetchall()
        for txid, inputs, outputs, amounts in coinjoins:
            rounded = [round(float(amount), 8) for amount in amounts]
            if (
                max((rounded.count(value) for value in set(rounded)), default=0)
                >= limits["coinjoin_equal_outputs"]
            ):
                evidence.append(
                    _make(
                        "coinjoin",
                        [txid],
                        [*inputs, *outputs],
                        {
                            "min_inputs": limits["coinjoin_min_inputs"],
                            "min_outputs": limits["coinjoin_min_outputs"],
                            "equal_outputs": limits["coinjoin_equal_outputs"],
                        },
                        min(0.9, 0.55 + 0.05 * len(inputs)),
                    )
                )
        rapid = db.execute(
            """
            SELECT a.txid,a.timestamp,a.input_addresses[1],a.output_addresses[1],0.0
            FROM tx a WHERE a.input_count=1 AND a.output_count=1 AND (
              EXISTS (SELECT 1 FROM tx b WHERE b.input_count=1 AND b.output_count=1
                AND b.input_addresses[1]=a.output_addresses[1]
                AND epoch(b.timestamp::TIMESTAMPTZ)-epoch(a.timestamp::TIMESTAMPTZ) BETWEEN 1 AND ?)
              OR EXISTS (SELECT 1 FROM tx b WHERE b.input_count=1 AND b.output_count=1
                AND b.output_addresses[1]=a.input_addresses[1]
                AND epoch(a.timestamp::TIMESTAMPTZ)-epoch(b.timestamp::TIMESTAMPTZ) BETWEEN 1 AND ?))
        """,
            [limits["rapid_max_gap_seconds"], limits["rapid_max_gap_seconds"]],
        ).fetchall()
        evidence.extend(
            _chains(
                rapid,
                "multihop",
                int(limits["rapid_min_hops"]),
                int(limits["rapid_max_gap_seconds"]),
                {
                    "min_hops": limits["rapid_min_hops"],
                    "max_gap_seconds": limits["rapid_max_gap_seconds"],
                },
            )
        )
        db.execute("""CREATE TEMP VIEW simple AS SELECT txid,timestamp,
          input_addresses[1] AS source,output_addresses[1] AS destination,src_ip
          FROM tx WHERE input_count=1 AND output_count=1""")
        activity_window = limits["activity_window_seconds"]
        grouped = (
            (
                "fanin",
                """SELECT destination,list(txid ORDER BY timestamp,txid),list(source ORDER BY timestamp,txid)
              FROM simple GROUP BY destination,floor(epoch(timestamp::TIMESTAMPTZ)/?)
              HAVING count(DISTINCT source)>=?""",
                "fanin_min_sources",
            ),
            (
                "fanout",
                """SELECT source,list(txid ORDER BY timestamp,txid),list(destination ORDER BY timestamp,txid)
              FROM simple GROUP BY source,floor(epoch(timestamp::TIMESTAMPTZ)/?)
              HAVING count(DISTINCT destination)>=?""",
                "fanout_min_destinations",
            ),
        )
        for kind, query, threshold in grouped:
            for anchor, txids, peers in db.execute(
                query, [activity_window, limits[threshold]]
            ).fetchall():
                evidence.append(
                    _make(
                        kind,
                        txids,
                        [anchor, *peers],
                        {
                            "min_counterparties": limits[threshold],
                            "window_seconds": activity_window,
                        },
                        min(0.9, 0.55 + 0.04 * len(set(peers))),
                    )
                )
        bursts = db.execute(
            """SELECT src_ip,list(txid ORDER BY timestamp,txid),
          list(source ORDER BY timestamp,txid),list(destination ORDER BY timestamp,txid)
          FROM simple GROUP BY src_ip,floor(epoch(timestamp::TIMESTAMPTZ)/?)
          HAVING count(DISTINCT txid)>=?""",
            [activity_window, limits["burst_min_transactions"]],
        ).fetchall()
        for _ip, txids, senders, receivers in bursts:
            evidence.append(
                _make(
                    "burst",
                    txids,
                    [*senders, *receivers],
                    {
                        "min_transactions": limits["burst_min_transactions"],
                        "window_seconds": activity_window,
                    },
                    min(0.85, 0.5 + 0.025 * len(txids)),
                )
            )
    return sorted(evidence, key=lambda item: (item.pattern_type, item.pattern_id))


def pattern_membership(patterns: list[PatternEvidence]) -> pl.DataFrame:
    """Explode candidate address membership into a narrow feature join table."""
    rows = [
        {"wallet_address": address, "pattern_type": pattern.pattern_type}
        for pattern in patterns
        for address in pattern.member_addresses
    ]
    return pl.DataFrame(
        rows, schema={"wallet_address": pl.String, "pattern_type": pl.String}
    ).unique()
