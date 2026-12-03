"""Read the minimum local tables needed for a sparse-wallet investigation."""

import json
import os
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
from app.ml.analyzer import ANALYSIS_DIR, get_analysis_paths
from app.ml.detail import BASELINE_FEATURES, _correlations_for
from app.ml.evidence import blind_spots, build_ledger
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.sparse import (
    counterfactual_check,
    dna_percentiles,
    expand_evidence,
    load_dna_centroids,
    next_best_actions,
    sparse_config,
    transaction_dna,
)
from app.ml.sufficiency import compute_sufficiency
from app.pipeline.storage import get_parquet_paths
from app.schemas.sparse import ExpandRequest, SparseExpansionResponse

INTERPRETATION = "Investigative lead; correlation is not identity. Review evidence and uncertainty."


def cache_path(wallet: str, analysis_dir: Path = ANALYSIS_DIR) -> Path:
    """Map an untrusted identifier to an inert cache filename."""
    return analysis_dir / "sparse_expansions" / (sha256(wallet.encode()).hexdigest() + ".json")


def _edge_rows(path: Path, wallet: str, hub_cap: int) -> tuple[list[dict[str, Any]], bool]:
    with duckdb.connect() as db:
        degree_rows = db.execute(
            "SELECT count(*) FROM read_parquet(?) WHERE source=? OR target=?",
            [str(path), wallet, wallet],
        ).fetchall()
        if degree_rows and int(degree_rows[0][0]) > hub_cap:
            return [], True
        first = db.sql(
            "SELECT * FROM read_parquet(?) WHERE source=? OR target=?",
            params=[str(path), wallet, wallet],
        ).pl()
        neighbors = sorted(set(first["source"].to_list() + first["target"].to_list()) - {wallet})
        if not neighbors:
            return first.to_dicts(), False
        degree = db.sql("""
            SELECT address,count(*) AS n FROM (
              SELECT source AS address FROM read_parquet(?) WHERE list_contains(?,source)
              UNION ALL
              SELECT target AS address FROM read_parquet(?) WHERE list_contains(?,target)
            ) GROUP BY address
        """, params=[str(path), neighbors, str(path), neighbors]).pl()
        eligible = degree.filter(pl.col("n") <= hub_cap)["address"].to_list()
        if not eligible:
            return first.to_dicts(), False
        second = db.sql(
            "SELECT * FROM read_parquet(?) WHERE list_contains(?,source) OR list_contains(?,target)",
            params=[str(path), eligible, eligible],
        ).pl()
    return pl.concat([first, second]).unique(subset=["evidence_id"]).to_dicts(), False


def expand_wallet(
    wallet: str, request: ExpandRequest, *,
    analysis_dir: Path = ANALYSIS_DIR, normalized_dir: Path | None = None,
    model_dir: Path | None = None,
) -> SparseExpansionResponse | None:
    """Expand a known wallet using stored, typed edges and actual transactions."""
    paths = get_analysis_paths(analysis_dir)
    normalized = get_parquet_paths(normalized_dir)
    dna_path = analysis_dir / "wallet_dna.parquet"
    edges_path = analysis_dir / "sparse_edges.parquet"
    if not all(path.is_file() for path in (paths["leads"], paths["features"],
                                                 normalized["transactions"], dna_path,
                                                 edges_path)):
        return None
    with duckdb.connect() as db:
        lead = db.sql("SELECT * FROM read_parquet(?) WHERE wallet_address=? LIMIT 1",
                      params=[str(paths["leads"]), wallet]).pl()
        if lead.is_empty():
            return None
        tx = db.sql("""SELECT txid,timestamp,input_addresses,output_addresses,
                          input_amounts,output_amounts,fee,script_type FROM read_parquet(?)
                          WHERE list_contains(input_addresses,?) OR list_contains(output_addresses,?)
                          ORDER BY timestamp,txid""",
                    params=[str(normalized["transactions"]), wallet, wallet]).pl()
        if tx.is_empty():
            return None
        feature = db.sql("SELECT * FROM read_parquet(?) WHERE wallet_address=? LIMIT 1",
                         params=[str(paths["features"]), wallet]).pl()
        dna_row = db.sql("SELECT * FROM read_parquet(?) WHERE wallet_address=? LIMIT 1",
                         params=[str(dna_path), wallet]).pl()
    row = lead.row(0, named=True)
    centroids = None
    selected_model = model_dir or (Path(os.environ["NIRIKSHAK_VERIFIED_MODEL_DIR"])
                                   if "NIRIKSHAK_VERIFIED_MODEL_DIR" in os.environ else None)
    if selected_model is not None and (selected_model / "dna_centroid_card.json").is_file():
        centroids = load_dna_centroids(selected_model, normalized["transactions"])
    own = tx.to_dicts()
    dna = transaction_dna(own, wallet=wallet, centroids=centroids,
                          relay_asn_class=float(dna_row["relay_asn_class"][0]),
                          precomputed_fee_zscore=float(dna_row["fee_rate_z_score"][0]))
    dna["percentiles"] = dna_percentiles(dna_path, dna["vector"])
    txids = sorted(set(tx["txid"].to_list()))
    correlations = _correlations_for([wallet], normalized["correlations"]).get(wallet, [])
    baselines = {name: float(str(pl.scan_parquet(paths["features"])
        .select(pl.col(name).median()).collect().item() or 0)) for name in BASELINE_FEATURES}
    ledger = build_ledger(row, txids, [], correlations, baselines)
    coverage = sum(feature[name][0] is not None for name in NUMERICAL_FEATURE_NAMES) / len(NUMERICAL_FEATURE_NAMES)
    count = int(row["transaction_count"])
    history = float(row.get("activity_duration_seconds") or 0) / 86400
    network_count = int(row.get("network_observation_count") or 0)
    before = compute_sufficiency(count, history, coverage, network_count, ledger.group_count())
    settings = sparse_config()
    if before.label == "LOW":
        edges, root_hub = _edge_rows(edges_path, wallet, settings["hub_degree_cap"])
        neighborhood = {wallet} | {str(edge["source"]) for edge in edges} | {
            str(edge["target"]) for edge in edges}
        priorities = (pl.scan_parquet(paths["leads"])
            .filter(pl.col("wallet_address").is_in(sorted(neighborhood)))
            .select("wallet_address", "priority_score").collect())
        expanded = expand_evidence(
            wallet, edges, dict(priorities.iter_rows()), float(row["priority_score"]),
            max_hops=request.max_hops, max_nodes=request.max_nodes,
            epsilon=request.epsilon, config=settings,
            reference_time=datetime.fromisoformat(str(row["last_seen"])),
        )
        if root_hub:
            expanded["stop_reason"] = "hub_cap"
    else:
        expanded = {"nodes_inspected": 0, "edges_inspected": 0,
                    "useful_evidence_items_found": 0, "expansion_efficiency": 0.0,
                    "stop_reason": "sufficiency_not_low", "added_neighbors": [],
                    "priority_before": float(row["priority_score"]),
                    "priority_after": float(row["priority_score"]),
                    "tier_before": str(row["priority_tier"]),
                    "tier_after": str(row["priority_tier"])}
    present_groups = {"Behavioural" if ledger.behavioural else "",
                      "Structural" if ledger.structural else "",
                      "Network/Contextual" if ledger.network_contextual else ""} - {""}
    for neighbor in expanded["added_neighbors"]:
        present_groups.add("Network/Contextual" if neighbor["evidence_type"] == "contextual"
                           else "Structural")
    after_groups = len(present_groups)
    after = compute_sufficiency(count, history, coverage, network_count, after_groups)
    signals = expanded["added_neighbors"]
    counterfactual = counterfactual_check(
        float(row["priority_score"]), signals,
        top_k=settings["counterfactual_top_k"],
        fragile_drop_fraction=settings["fragile_drop_fraction"],
        context_cap=settings["priority_context_cap"],
    )
    actions = next_best_actions(wallet, ledger.model_dump(), expanded,
                                fragile=counterfactual["fragile"],
                                low_sufficiency=before.label == "LOW")
    provenance = {"dataset_sha256": str(row["dataset_sha256"]),
                  "model_version": str(row["model_version"]),
                  "run_id": str(row["run_id"]), "data_source": str(row["data_source"]),
                  "rule_versions": [str(row["correlation_rule_version"])],
                  "sparse_rule_version": "6-1"}
    summary_path = analysis_dir / "analysis_summary.json"
    if summary_path.is_file():
        provenance["run_at"] = json.loads(summary_path.read_text(encoding="utf-8"))["analyzed_at"]
    response = SparseExpansionResponse.model_validate({
        "wallet": wallet, "dna": dna, "sufficiency_before": before,
        "sufficiency_after": after, "expansion_log": expanded,
        "previous_priority": expanded["priority_before"],
        "new_priority": expanded["priority_after"],
        "previous_tier": expanded["tier_before"], "new_tier": expanded["tier_after"],
        "counterfactual": counterfactual, "fragile": counterfactual["fragile"],
        "next_best_actions": actions,
        "blind_spots": blind_spots(ledger, before, str(row["data_source"])),
        "provenance": provenance, "how_to_read_this": INTERPRETATION,
    })
    target = cache_path(wallet, analysis_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(response.model_dump_json(), encoding="utf-8")
    temporary.replace(target)
    return response


def cached_expansion(wallet: str, analysis_dir: Path = ANALYSIS_DIR) -> SparseExpansionResponse | None:
    """Read only a cache tied to the current analysis run."""
    target = cache_path(wallet, analysis_dir)
    if not target.is_file():
        return None
    document = json.loads(target.read_text(encoding="utf-8"))
    lead_path = get_analysis_paths(analysis_dir)["leads"]
    with duckdb.connect() as db:
        row = db.execute("SELECT run_id FROM read_parquet(?) WHERE wallet_address=? LIMIT 1",
                         [str(lead_path), wallet]).fetchone()
    if row is None or document["provenance"]["run_id"] != row[0]:
        return None
    summary_path = analysis_dir / "analysis_summary.json"
    if summary_path.is_file():
        current = json.loads(summary_path.read_text(encoding="utf-8"))["analyzed_at"]
        if document["provenance"].get("run_at") != current:
            return None
    return SparseExpansionResponse.model_validate(document)
