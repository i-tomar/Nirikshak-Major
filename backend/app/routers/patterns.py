"""Read-only, paginated pattern evidence without hidden labels."""

import json
from pathlib import Path
from typing import Literal

import duckdb
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter()
PATTERNS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "analysis" / "patterns.parquet"
)


class PatternItem(BaseModel):
    pattern_id: str
    pattern_type: str
    member_txids: list[str]
    member_addresses: list[str]
    parameters: dict[str, int | float]
    confidence: float
    evidence_type: str
    chain_length: int | None
    total_peeled: float | None


class PatternPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PatternItem]


@router.get("", response_model=PatternPage)
def list_patterns(
    type: Literal["peeling", "coinjoin", "fanin", "fanout", "multihop", "burst"]
    | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
) -> PatternPage:
    """List evidence with validated filters and parameterized SQL."""
    if not PATTERNS_PATH.exists():
        raise HTTPException(404, "Pattern analysis is unavailable")
    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(PATTERNS_PATH)).create_view("patterns")
        total = db.execute(
            "SELECT count(*) FROM patterns WHERE ? IS NULL OR pattern_type = ?",
            [type, type],
        ).fetchone()
        rows = db.execute(
            """
            SELECT pattern_id,pattern_type,member_txids,member_addresses,parameters_json,
              confidence,evidence_type,chain_length,total_peeled
            FROM patterns WHERE ? IS NULL OR pattern_type = ?
            ORDER BY pattern_id LIMIT ? OFFSET ?
        """,
            [type, type, limit, offset],
        ).fetchall()
    return PatternPage(
        total=int(total[0]) if total else 0,
        limit=limit,
        offset=offset,
        items=[
            PatternItem(
                pattern_id=row[0],
                pattern_type=row[1],
                member_txids=row[2],
                member_addresses=row[3],
                parameters=json.loads(row[4]),
                confidence=row[5],
                evidence_type=row[6],
                chain_length=row[7],
                total_peeled=row[8],
            )
            for row in rows
        ],
    )
