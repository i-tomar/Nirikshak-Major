"""
NIRIKSHAK AI — Investigative Leads & Alerts Router (Phase 4)

Endpoints:
- GET /api/alerts: Retrieve ranked, prioritized investigative leads with configurable filters.
- GET /api/alerts/{id}: Inspect full lead dossier, including Why-Flagged evidence and sub-scores.
"""

import json
import math
from pathlib import Path
from typing import Any, Literal

import duckdb
import polars as pl
from app.ml.analyzer import get_analysis_paths, has_analysis_data
from app.ml.detail import generate_details
from app.ml.evidence import EvidenceReason
from app.pipeline.storage import get_parquet_paths
from app.schemas.analysis import (
    AlertChangeResponse,
    AlertDetailResponse,
    AlertItem,
    AlertsListResponse,
)
from fastapi import APIRouter, HTTPException, Query, status

router = APIRouter()


def _optional_text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value)


@router.get("", response_model=AlertsListResponse, status_code=status.HTTP_200_OK)
def list_alerts(
    limit: int = Query(
        50, ge=1, le=500, description="Maximum number of leads to return"
    ),
    min_risk_score: float = Query(
        0.0, ge=0.0, le=100.0, description="Minimum risk score threshold"
    ),
    risk_level: str | None = Query(
        None, description="Filter by risk tier: CRITICAL, HIGH, MEDIUM, LOW"
    ),
    offset: int = Query(0, ge=0, le=1_000_000),
    pattern: Literal["peeling", "coinjoin", "fanin", "fanout", "multihop", "burst"]
    | None = None,
):
    """
    Retrieve ranked investigative leads sorted deterministically by risk score and anomaly score.
    """
    if not has_analysis_data():
        return AlertsListResponse(
            total_leads=0,
            filtered_count=0,
            returned_count=0,
            leads=[],
            limit=limit,
            offset=offset,
        )

    leads_path = get_analysis_paths()["leads"].resolve().as_posix()
    available_columns = set(pl.scan_parquet(leads_path).collect_schema().names())
    has_pattern = "pattern_name" in available_columns
    has_data_source = "data_source" in available_columns
    tier = risk_level.strip().upper() if risk_level else None
    base_args = [leads_path, min_risk_score, tier, tier]
    with duckdb.connect() as con:
        total_leads_row = con.execute(
            "SELECT COUNT(*) FROM read_parquet(?)", [leads_path]
        ).fetchone()
        total_leads = int(total_leads_row[0]) if total_leads_row else 0
        if has_pattern:
            filtered_count_row = con.execute(
                """SELECT COUNT(*) FROM read_parquet(?)
                   WHERE risk_score >= ? AND (? IS NULL OR upper(risk_level) = ?)
                     AND (? IS NULL OR pattern_name = ?)""",
                [*base_args, pattern, pattern],
            ).fetchone()
            df_results = con.execute(
                """SELECT *, total_input_amount + total_output_amount AS total_volume
                   FROM read_parquet(?)
                   WHERE risk_score >= ? AND (? IS NULL OR upper(risk_level) = ?)
                     AND (? IS NULL OR pattern_name = ?)
                   ORDER BY rank LIMIT ? OFFSET ?""",
                [*base_args, pattern, pattern, limit, offset],
            ).fetch_df()
        elif pattern is None:
            filtered_count_row = con.execute(
                """SELECT COUNT(*) FROM read_parquet(?)
                   WHERE risk_score >= ? AND (? IS NULL OR upper(risk_level) = ?)""",
                base_args,
            ).fetchone()
            df_results = con.execute(
                """SELECT *, total_input_amount + total_output_amount AS total_volume
                   FROM read_parquet(?)
                   WHERE risk_score >= ? AND (? IS NULL OR upper(risk_level) = ?)
                   ORDER BY rank LIMIT ? OFFSET ?""",
                [*base_args, limit, offset],
            ).fetch_df()
        else:
            filtered_count_row = None
            df_results = con.execute(
                "SELECT * FROM read_parquet(?) WHERE FALSE", [leads_path]
            ).fetch_df()
        filtered_count = int(filtered_count_row[0]) if filtered_count_row else 0
        sources = (
            con.execute(
                """SELECT DISTINCT data_source FROM read_parquet(?)
                   WHERE data_source IS NOT NULL ORDER BY data_source""",
                [leads_path],
            ).fetchall()
            if has_data_source
            else []
        )

    items: list[AlertItem] = []
    for _, r in df_results.iterrows():
        reasons_list = json.loads(r["reasons_json"]) if r["reasons_json"] else []
        confidence = r.get("confidence")
        pattern_name = r.get("pattern_name")
        data_source = r.get("data_source")
        primary_reason = (
            reasons_list[0]["explanation"]
            if reasons_list
            else f"Entity flagged with {r['risk_level']} risk priority."
        )

        items.append(
            AlertItem(
                alert_id=str(r["alert_id"]),
                rank=int(r["rank"]),
                wallet_address=str(r["wallet_address"]),
                risk_score=float(r["risk_score"]),
                confidence=(
                    float(confidence)
                    if confidence is not None and math.isfinite(float(confidence))
                    else None
                ),
                risk_level=str(r["risk_level"]),
                anomaly_score=float(r["anomaly_score"]),
                anomaly_percentile=float(r["anomaly_percentile"]),
                transaction_count=int(r["transaction_count"]),
                total_volume=round(float(r["total_volume"]), 4),
                unique_ip_count=int(r["unique_ip_count"]),
                unique_country_count=int(r["unique_country_count"]),
                primary_reason=primary_reason,
                pattern_name=_optional_text(pattern_name),
                data_source=_optional_text(data_source),
            )
        )

    return AlertsListResponse(
        total_leads=total_leads,
        filtered_count=filtered_count,
        returned_count=len(items),
        leads=items,
        limit=limit,
        offset=offset,
        data_source=(
            str(sources[0][0])
            if len(sources) == 1 and sources[0][0]
            else "mixed" if sources else None
        ),
    )


@router.get(
    "/{alert_id}", response_model=AlertDetailResponse, status_code=status.HTTP_200_OK
)
def get_alert_detail(alert_id: str):
    """
    Retrieve full investigative dossier for a specific lead by alert ID or wallet address.
    """
    if not 1 <= len(alert_id) <= 128:
        raise HTTPException(status_code=404, detail="Investigative lead not found")
    if not has_analysis_data():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No analysis results available. Run /api/analysis/run first.",
        )

    leads_path = get_analysis_paths()["leads"].resolve().as_posix()
    clean_id = alert_id.strip()
    with duckdb.connect() as con:
        df = con.execute(
            """SELECT * FROM read_parquet(?)
               WHERE alert_id = ? OR wallet_address = ? LIMIT 1""",
            [leads_path, clean_id, clean_id],
        ).fetch_df()
    if df.empty:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Investigative lead not found"
        )

    r = df.iloc[0].to_dict()
    reasons_raw = json.loads(r.get("reasons_json", "[]"))
    reasons = [EvidenceReason(**res) for res in reasons_raw]

    subscores = {
        "anomaly": float(r.get("sub_anomaly_score", 0.0)),
        "activity": float(r.get("sub_activity_score", 0.0)),
        "network": float(r.get("sub_network_score", 0.0)),
        "behavior": float(r.get("sub_behavior_score", 0.0)),
    }

    feature_metrics = {
        "transaction_count": int(r.get("transaction_count", 0)),
        "input_transaction_count": int(r.get("input_transaction_count", 0)),
        "output_transaction_count": int(r.get("output_transaction_count", 0)),
        "total_input_amount": float(r.get("total_input_amount", 0.0)),
        "total_output_amount": float(r.get("total_output_amount", 0.0)),
        "wallet_degree": int(r.get("wallet_degree", 0)),
        "unique_counterparties": int(r.get("unique_counterparty_count", 0)),
        "burstiness": float(r.get("burstiness", 0.0)),
        "amount_fragmentation_score": float(r.get("amount_fragmentation_score", 0.0)),
    }

    transaction_summary = {
        "total_transactions": int(r.get("transaction_count", 0)),
        "total_input_btc": float(r.get("total_input_amount", 0.0)),
        "total_output_btc": float(r.get("total_output_amount", 0.0)),
        "first_seen": str(r.get("first_seen", "")),
        "last_seen": str(r.get("last_seen", "")),
    }

    network_summary = {
        "unique_ip_count": int(r.get("unique_ip_count", 0)),
        "unique_country_count": int(r.get("unique_country_count", 0)),
        "unique_asn_count": int(r.get("unique_asn_count", 0)),
    }

    payload: dict[str, Any] = {}
    detail_path = get_analysis_paths()["leads"].parent / "alert_details.parquet"
    if detail_path.is_file():
        with duckdb.connect() as con:
            saved = con.execute(
                "SELECT payload_json FROM read_parquet(?) WHERE wallet_address = ? LIMIT 1",
                [detail_path.resolve().as_posix(), str(r["wallet_address"])],
            ).fetchone()
        if saved:
            payload = json.loads(saved[0])
    if not payload:
        features_path = get_analysis_paths().get("features")
        normalized = get_parquet_paths()
        if features_path is not None and features_path.is_file() and all(normalized[name].is_file() for name in (
            "transactions", "tx_inputs", "tx_outputs"
        )):
            source_row = pl.read_parquet(leads_path).filter(
                pl.col("wallet_address") == str(r["wallet_address"])
            ).head(1)
            pattern_path = detail_path.parent / "patterns.parquet"
            patterns = pl.read_parquet(pattern_path).to_dicts() if pattern_path.is_file() else []
            table, _, _ = generate_details(
                source_row, pl.read_parquet(features_path), patterns, normalized,
                None, top_k=1, run_at=str(r.get("last_seen", "")),
            )
            payload = json.loads(table["payload_json"][0])
    return AlertDetailResponse(
        alert_id=str(r["alert_id"]),
        rank=int(r["rank"]),
        wallet_address=str(r["wallet_address"]),
        risk_score=float(r["risk_score"]),
        confidence=(
            float(r["confidence"]) if r.get("confidence") is not None else None
        ),
        risk_level=str(r["risk_level"]),
        anomaly_score=float(r["anomaly_score"]),
        anomaly_percentile=float(r["anomaly_percentile"]),
        subscores=subscores,
        reasons=reasons,
        feature_metrics=feature_metrics,
        transaction_summary=transaction_summary,
        network_summary=network_summary,
        **payload,
    )


@router.get("/{alert_id}/changes", response_model=AlertChangeResponse)
def get_alert_changes(alert_id: str) -> AlertChangeResponse:
    """Return a bounded previous-run comparison or a clean missing state."""
    if not 1 <= len(alert_id) <= 128 or not has_analysis_data():
        raise HTTPException(status_code=404, detail="Investigative lead not found")
    path = get_analysis_paths()["leads"].resolve().as_posix()
    with duckdb.connect() as con:
        found = con.execute(
            "SELECT wallet_address FROM read_parquet(?) WHERE alert_id = ? OR wallet_address = ? LIMIT 1",
            [path, alert_id, alert_id],
        ).fetchone()
    if found is None:
        raise HTTPException(status_code=404, detail="Investigative lead not found")
    changes_path = Path(path).parent / "alert_changes.json"
    if not changes_path.is_file() or changes_path.stat().st_size > 2_000_000:
        return AlertChangeResponse(status="no_previous_run")
    changes = json.loads(changes_path.read_text(encoding="utf-8"))
    return AlertChangeResponse.model_validate(
        changes.get("changes", {}).get(str(found[0]), {"status": "no_previous_run"})
    )
