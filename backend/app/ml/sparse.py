"""Deterministic transaction DNA and bounded contextual evidence expansion.

Only the offline trainer passes labels to ``fit_pattern_centroids``. Runtime
functions consume verified centroids and observed transactions or typed edges.
"""

import json
import math
import re
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
from app.ml.propagation import propagation_config
from app.ml.risk import RiskThresholds

CONFIG = Path(__file__).resolve().parents[2] / "config" / "sparse.json"
SCRIPT_TYPES = ("P2PKH", "P2SH", "P2WPKH", "P2WSH", "P2TR")
DNA_COMPONENTS = (
    "script_p2pkh", "script_p2sh", "script_p2wpkh", "script_p2wsh", "script_p2tr",
    "input_count", "output_count", "output_shape", "round_amount_flag",
    "change_ratio", "dust_fraction", "fee_rate_z_score", "hour_of_day",
    "burst_proximity_hours", "relay_asn_class",
)
PATTERN_NAMES = ("peeling", "coinjoin", "fanin", "rapid_multihop")


def load_dna_centroids(model_dir: Path, data_path: Path) -> dict[str, list[float]]:
    """Verify centroid, parent-model and source hashes before reading patterns."""
    card = json.loads((model_dir / "dna_centroid_card.json").read_text(encoding="utf-8"))
    model_card = json.loads((model_dir / "model_card.json").read_text(encoding="utf-8"))
    def digest(path: Path) -> str:
        value = sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                value.update(chunk)
        return value.hexdigest()
    if (card["components"] != list(DNA_COMPONENTS)
            or digest(model_dir / "dna_centroids.json") != card["centroid_file_sha256"]
            or digest(model_dir / "supervised_model.joblib") != card["model_file_sha256"]
            or model_card["model_file_sha256"] != card["model_file_sha256"]
            or digest(data_path) != card["data_sha256"]):
        raise ValueError("DNA centroid provenance mismatch")
    result = json.loads((model_dir / "dna_centroids.json").read_text(encoding="utf-8"))
    if not isinstance(result, dict) or any(name not in PATTERN_NAMES or
            not isinstance(vector, list) or len(vector) != len(DNA_COMPONENTS)
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
            for name, vector in result.items()):
        raise ValueError("Invalid DNA centroid artifact")
    return result


def build_dna_table(transactions_path: Path, correlations_path: Path | None = None) -> pl.DataFrame:
    """Aggregate the population fingerprint in DuckDB without Python row objects."""
    with duckdb.connect() as db:
        db.execute("SET TimeZone='UTC'")
        table = db.sql("""
            WITH events AS (
              SELECT txid,timestamp,script_type,fee,
                len(input_addresses) AS n_in,len(output_addresses) AS n_out,
                output_amounts,
                unnest(list_distinct(list_concat(input_addresses,output_addresses))) AS wallet_address
              FROM read_parquet(?)
            ), per_event AS (
              SELECT *,fee/greatest(1,n_in+n_out) AS fee_rate,
                epoch(timestamp::TIMESTAMPTZ) AS seconds,
                epoch(timestamp::TIMESTAMPTZ)-lag(epoch(timestamp::TIMESTAMPTZ))
                  OVER(PARTITION BY wallet_address ORDER BY timestamp,txid) AS gap_seconds
              FROM events
            ), fee_stats AS (SELECT avg(fee_rate) AS mean_rate,
                                    stddev_pop(fee_rate) AS std_rate FROM per_event)
            SELECT wallet_address,
              avg((script_type='P2PKH')::INT) AS script_p2pkh,
              avg((script_type='P2SH')::INT) AS script_p2sh,
              avg((script_type='P2WPKH')::INT) AS script_p2wpkh,
              avg((script_type='P2WSH')::INT) AS script_p2wsh,
              avg((script_type='P2TR')::INT) AS script_p2tr,
              avg(n_in) AS input_count,avg(n_out) AS output_count,
              avg(CASE WHEN len(output_amounts)>0 AND list_max(output_amounts)>0
                THEN list_min(output_amounts)/list_max(output_amounts) ELSE 0 END) AS output_shape,
              avg(CASE WHEN len(output_amounts)>0 THEN
                len(list_filter(output_amounts,lambda x: abs(x-round(x,2))<0.00000001))::DOUBLE
                  /len(output_amounts) ELSE 0 END) AS round_amount_flag,
              avg(CASE WHEN len(output_amounts)>0 AND list_sum(output_amounts)>0
                THEN list_max(output_amounts)/list_sum(output_amounts) ELSE 0 END) AS change_ratio,
              avg(CASE WHEN len(output_amounts)>0 THEN
                len(list_filter(output_amounts,lambda x: x<0.00000546))::DOUBLE
                  /len(output_amounts) ELSE 0 END) AS dust_fraction,
              coalesce((avg(fee_rate)-max(fee_stats.mean_rate))/nullif(max(fee_stats.std_rate),0),0)
                AS fee_rate_z_score,
              avg(hour(timezone('UTC',timestamp::TIMESTAMPTZ)))/23 AS hour_of_day,
              coalesce(least(min(gap_seconds)/3600,720)/720,1) AS burst_proximity_hours
            FROM per_event CROSS JOIN fee_stats GROUP BY wallet_address
            ORDER BY wallet_address
        """, params=[str(transactions_path)]).pl()
    if correlations_path is not None and correlations_path.is_file():
        classes = (pl.scan_parquet(correlations_path)
            .filter(pl.col("target_type") == "asn")
            .with_columns(pl.when(pl.col("caveat").str.contains("COMMON_INFRASTRUCTURE"))
                .then(2.0).otherwise(1.0).alias("relay_asn_class"))
            .group_by("wallet_address").agg(pl.col("relay_asn_class").max())
            .collect())
        table = table.join(classes, on="wallet_address", how="left")
    else:
        table = table.with_columns(pl.lit(None, dtype=pl.Float64).alias("relay_asn_class"))
    return table.with_columns(pl.col("relay_asn_class").fill_null(0.0))


def sparse_config(path: Path = CONFIG) -> dict[str, Any]:
    """Validate bounds and weights before any graph traversal or scoring."""
    values = json.loads(path.read_text(encoding="utf-8"))
    if set(values) != {
        "max_hops", "max_nodes", "hub_degree_cap", "time_decay_days",
        "edge_type_weights", "shared_infrastructure_bonus", "epsilon",
        "priority_context_cap", "counterfactual_top_k", "fragile_drop_fraction",
    }:
        raise ValueError("Invalid sparse settings")
    if (type(values["max_hops"]) is not int or not 1 <= values["max_hops"] <= 2
            or type(values["max_nodes"]) is not int or not 1 <= values["max_nodes"] <= 150
            or type(values["hub_degree_cap"]) is not int
            or not 1 <= values["hub_degree_cap"] <= propagation_config()["hub_degree_cap"]
            or type(values["counterfactual_top_k"]) is not int
            or not 1 <= values["counterfactual_top_k"] <= 10):
        raise ValueError("Invalid sparse integer limit")
    weights = values["edge_type_weights"]
    if not isinstance(weights, dict) or set(weights) != {"direct", "inferred", "contextual"}:
        raise ValueError("Invalid sparse edge weights")
    if any(type(weight) not in (int, float) or not 0 <= weight <= 1 for weight in weights.values()):
        raise ValueError("Invalid sparse edge weight")
    if not weights["direct"] > weights["inferred"] > weights["contextual"]:
        raise ValueError("Sparse edge quality order is invalid")
    for name, lower, upper in (
        ("time_decay_days", 0, 3650), ("shared_infrastructure_bonus", 1, 2),
        ("epsilon", 0, 1), ("priority_context_cap", 0, 100),
        ("fragile_drop_fraction", 0, 1),
    ):
        value = values[name]
        if type(value) not in (int, float) or not math.isfinite(value) or not lower < value <= upper:
            raise ValueError(f"Invalid sparse setting: {name}")
    return values


def _timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def transaction_dna(
    transactions: list[dict[str, Any]], *, wallet: str,
    population: dict[str, list[float]] | None = None,
    centroids: dict[str, list[float]] | None = None,
    relay_asn_class: float = 0.0,
    fee_population: tuple[float, float] = (0.0, 0.0),
    precomputed_fee_zscore: float | None = None,
) -> dict[str, Any]:
    """Fingerprint the wallet's own transactions; return bounded, signed context."""
    own = sorted((tx for tx in transactions if wallet in (
        (tx.get("input_addresses") or []) + (tx.get("output_addresses") or [])
    )), key=lambda tx: (str(tx["timestamp"]), str(tx["txid"])))
    if not own:
        raise ValueError("Wallet has no observed transactions")
    count = len(own)
    scripts = [str(tx.get("script_type", "")) for tx in own]
    output_lists = [[float(value) for value in tx.get("output_amounts") or []] for tx in own]
    outputs = [value for values in output_lists for value in values]
    input_counts = [len(tx.get("input_addresses") or []) for tx in own]
    output_counts = [len(values) for values in output_lists]
    shape = [min(values) / max(values) if values and max(values) > 0 else 0.0
             for values in output_lists]
    round_flag = [float(abs(value - round(value, 2)) < 1e-8) for value in outputs]
    change_ratio = [max(values) / sum(values) if values and sum(values) > 0 else 0.0
                    for values in output_lists]
    dust = [float(value < 0.00000546) for value in outputs]
    fee_rates = [float(tx.get("fee") or 0) / max(1, len(tx.get("input_addresses") or [])
                                                    + len(tx.get("output_addresses") or []))
                 for tx in own]
    fee_mean, fee_std = fee_population
    times = [_timestamp(tx["timestamp"]) for tx in own]
    gaps = [abs((later - earlier).total_seconds()) / 3600
            for earlier, later in pairwise(times)]
    nearest = min(gaps) if gaps else 720.0
    values = [
        scripts.count(script) / count for script in SCRIPT_TYPES
    ] + [
        sum(input_counts) / count, sum(output_counts) / count, sum(shape) / count,
        sum(round_flag) / len(round_flag) if round_flag else 0.0,
        sum(change_ratio) / count, sum(dust) / len(dust) if dust else 0.0,
        precomputed_fee_zscore if precomputed_fee_zscore is not None else
        (((sum(fee_rates) / count) - fee_mean) / fee_std if fee_std > 0 else 0.0),
        sum(time.hour for time in times) / (23 * count),
        min(nearest, 24 * 30) / (24 * 30), relay_asn_class,
    ]
    vector = dict(zip(DNA_COMPONENTS, [round(value, 8) for value in values]))
    percentiles = {}
    for name, value in vector.items():
        reference = sorted((population or {}).get(name, []))
        percentiles[name] = (
            round(sum(item <= value for item in reference) / len(reference), 6)
            if reference else None
        )
    nearest_pattern: str | None = None
    similarity: float | None = None
    for name in PATTERN_NAMES:
        centroid = (centroids or {}).get(name)
        if centroid is None or len(centroid) != len(values):
            continue
        distance = sum((a - b) ** 2 for a, b in zip(values, centroid)) / len(values)
        candidate = round(1 / (1 + math.sqrt(distance)), 6)
        if similarity is None or candidate > similarity:
            nearest_pattern, similarity = name, candidate
    explanation = (
        f"Observed {count} wallet transaction{'s' if count != 1 else ''}; "
        f"the fingerprint is closest to the {nearest_pattern.replace('_', ' ')} pattern centroid."
        if nearest_pattern else
        f"Observed {count} wallet transaction{'s' if count != 1 else ''}; "
        "no verified training-pattern centroid is available."
    )
    return {"vector": vector, "percentiles": percentiles,
            "nearest_pattern": nearest_pattern, "similarity": similarity,
            "explanation": explanation}


def dna_percentiles(table_path: Path, vector: dict[str, float]) -> dict[str, float]:
    """Scan the complete population once for component empirical percentiles."""
    result = (pl.scan_parquet(table_path).select(
        [(pl.col(name).fill_null(0) <= value).mean().alias(name)
         for name, value in vector.items()]
    ).collect()).row(0, named=True)
    return {name: round(float(result[name]), 6) for name in vector}


def fit_pattern_centroids(
    vectors: dict[str, dict[str, float]], training_wallets: set[str],
    training_pattern_labels: dict[str, str],
) -> dict[str, list[float]]:
    """Fit only rows explicitly assigned to training, ignoring all other labels."""
    grouped: dict[str, list[list[float]]] = defaultdict(list)
    for wallet in sorted(training_wallets):
        name = training_pattern_labels.get(wallet)
        if name in PATTERN_NAMES and wallet in vectors:
            grouped[name].append([vectors[wallet][component] for component in DNA_COMPONENTS])
    return {name: [round(sum(row[i] for row in rows) / len(rows), 8)
                   for i in range(len(DNA_COMPONENTS))]
            for name, rows in sorted(grouped.items())}


def _tier(score: float) -> str:
    thresholds = RiskThresholds()
    if score >= thresholds.critical:
        return "CRITICAL"
    if score >= thresholds.high:
        return "HIGH"
    if score >= thresholds.medium:
        return "MEDIUM"
    return "LOW"


def expand_evidence(
    wallet: str, edges: list[dict[str, Any]], priorities: dict[str, float],
    base_priority: float, *, max_hops: int | None = None, max_nodes: int | None = None,
    epsilon: float | None = None, config: dict[str, Any] | None = None,
    reference_time: datetime | None = None,
) -> dict[str, Any]:
    """Inspect at most the configured wallet nodes and retain ranked useful links."""
    settings = sparse_config() if config is None else config
    hops = min(settings["max_hops"] if max_hops is None else max_hops,
               settings["max_hops"], 2)
    budget = min(settings["max_nodes"] if max_nodes is None else max_nodes,
                 settings["max_nodes"], 150)
    threshold = settings["epsilon"] if epsilon is None else epsilon
    if not 1 <= hops <= 2 or not 1 <= budget <= 150 or not 0 <= threshold <= 1:
        raise ValueError("Invalid expansion bound")
    adjacent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        if edge["source"] == edge["target"]:
            continue
        adjacent[str(edge["source"])].append(edge)
        adjacent[str(edge["target"])].append({**edge, "source": edge["target"],
                                             "target": edge["source"]})
    degrees = {node: len({str(edge["target"]) for edge in links})
               for node, links in adjacent.items()}
    seen = {wallet}
    frontier = [wallet]
    added: list[dict[str, Any]] = []
    inspected_nodes = 0
    inspected_edges = 0
    stop_reason = "hop_limit"
    for hop in range(1, hops + 1):
        candidates: list[tuple[float, str, str, dict[str, Any]]] = []
        for source in sorted(frontier):
            if degrees.get(source, 0) > settings["hub_degree_cap"]:
                continue
            for edge in adjacent.get(source, []):
                inspected_edges += 1
                target = str(edge["target"])
                if target in seen:
                    continue
                age_days = 0.0
                if reference_time is not None and edge.get("timestamp") is not None:
                    age_days = max(0.0, (reference_time - _timestamp(edge["timestamp"])).total_seconds() / 86400)
                recency = math.exp(-age_days / settings["time_decay_days"])
                kind = str(edge.get("evidence_type", "contextual"))
                weight = settings["edge_type_weights"].get(kind, 0.0)
                priority = max(0.0, min(100.0, priorities.get(target, 0.0))) / 100
                bonus = settings["shared_infrastructure_bonus"] if edge.get("shared_infrastructure") else 1.0
                relevance = weight * recency * priority * bonus
                candidates.append((relevance, target, source, edge))
        candidates.sort(key=lambda item: (-item[0], item[1], item[2],
                                          str(item[3].get("evidence_id", ""))))
        next_frontier = []
        for relevance, target, source, edge in candidates:
            if target in seen:
                continue
            if inspected_nodes >= budget:
                stop_reason = "node_budget"
                break
            inspected_nodes += 1
            seen.add(target)
            contribution = min(settings["priority_context_cap"],
                               settings["priority_context_cap"] * relevance
                               * max(0.0, min(1.0, float(edge.get("confidence", 0.0)))))
            if contribution / 100 < threshold:
                stop_reason = "epsilon"
                break
            item = {"wallet": target, "via": source, "hop": hop,
                    "edge_id": str(edge.get("evidence_id") or f"edge:{source}:{target}"),
                    "evidence_type": str(edge.get("evidence_type", "contextual")),
                    "relevance": round(relevance, 8),
                    "priority_contribution": round(contribution, 6),
                    "reason": (f"Selected {target} through a {edge.get('evidence_type', 'contextual')!s} "
                               f"link from {source}; relevance {relevance:.3f}."),
                }
            added.append(item)
            next_frontier.append(target)
        if stop_reason in {"node_budget", "epsilon"}:
            break
        frontier = next_frontier
        if not frontier:
            stop_reason = "no_relevant_neighbors"
            break
    useful = len(added)
    total_contribution = min(settings["priority_context_cap"],
                             sum(item["priority_contribution"] for item in added))
    new_priority = round(min(100.0, base_priority + total_contribution), 2)
    return {"nodes_inspected": inspected_nodes, "edges_inspected": inspected_edges,
            "useful_evidence_items_found": useful,
            "expansion_efficiency": round(useful / inspected_nodes, 6) if inspected_nodes else 0.0,
            "stop_reason": stop_reason, "added_neighbors": added,
            "priority_before": round(base_priority, 2), "priority_after": new_priority,
            "tier_before": _tier(base_priority), "tier_after": _tier(new_priority)}


def counterfactual_check(
    base_priority: float, signals: list[dict[str, Any]], *,
    top_k: int = 3, fragile_drop_fraction: float = 0.5,
    context_cap: float = 100.0,
) -> dict[str, Any]:
    """Remove each strongest signal and all together from the same priority blend."""
    if (not 1 <= top_k <= 10 or not 0 < fragile_drop_fraction <= 1
            or not 0 < context_cap <= 100):
        raise ValueError("Invalid counterfactual setting")
    ordered = sorted(signals, key=lambda item: (-float(item["priority_contribution"]),
                                               str(item["edge_id"])))[:top_k]
    total = sum(max(0.0, float(item["priority_contribution"])) for item in signals)
    original = min(100.0, base_priority + min(context_cap, total))
    removals: list[dict[str, Any]] = []
    for item in ordered:
        without = min(100.0, base_priority + min(
            context_cap, total - float(item["priority_contribution"])))
        delta = round(original - without, 6)
        removals.append({"edge_id": str(item["edge_id"]), "priority_without": round(without, 2),
                         "delta": delta, "tier_without": _tier(without)})
    joint = min(100.0, base_priority + min(context_cap,
        total - sum(float(item["priority_contribution"]) for item in ordered)))
    fragile = any(float(item["delta"]) / original > fragile_drop_fraction or
                  item["tier_without"] != _tier(original) for item in removals) if original else False
    return {"original_priority": round(original, 2), "original_tier": _tier(original),
            "removals": removals, "all_top_k_without": round(joint, 2),
            "all_top_k_delta": round(original - joint, 6), "fragile": fragile}


def next_best_actions(
    wallet: str, ledger: dict[str, list[dict[str, Any]]],
    expansion: dict[str, Any], *, fragile: bool, low_sufficiency: bool,
) -> list[dict[str, str]]:
    """Suggest only actions supported by a named item or measured sparse state."""
    actions: list[dict[str, str]] = []
    structural = ledger.get("structural", [])
    network = ledger.get("network_contextual", [])
    cluster = next((item for item in structural if item.get("reference") == "cluster:common_input"), None)
    if cluster:
        cluster_name = str(cluster.get("value") or "the recorded group")
        actions.append({"action": f"Review common-input cluster {cluster_name} as an inferred lead.",
                        "justification": "A cluster evidence item is present.",
                        "evidence_item_id": str(cluster["id"])})
    asn = next((item for item in network if "asn" in str(item.get("reference", ""))), None)
    if asn:
        candidate = str(asn.get("value") or "")
        asn_name = candidate if re.fullmatch(r"AS[0-9]{1,10}", candidate) else "the recorded ASN"
        actions.append({"action": f"Check {asn_name} in its recorded correlation time window.",
                        "justification": "An ASN correlation item is present.",
                        "evidence_item_id": str(asn["id"])})
    direct = next((item for item in ledger.get("behavioural", []) if item.get("source_txids")), None)
    if direct:
        actions.append({"action": "Where lawfully authorised, request relevant service records for the wallet address.",
                        "justification": "A directly observed transaction is available for review.",
                        "evidence_item_id": str(direct["id"])})
    if low_sufficiency:
        actions.append({"action": "Re-check this lead after more transaction history accumulates.",
                        "justification": "Evidence sufficiency is LOW.",
                        "evidence_item_id": "sufficiency:low"})
    if fragile or (network and not structural and not ledger.get("behavioural")):
        source_id = (expansion.get("added_neighbors") or [{}])[0].get("edge_id", "counterfactual:fragile")
        actions.append({"action": "Treat this lead as low confidence until the fragile or contextual link is checked.",
                        "justification": "A single link changes the tier or only contextual evidence is available.",
                        "evidence_item_id": str(source_id)})
    return actions[:5]
