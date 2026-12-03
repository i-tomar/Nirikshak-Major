"""Build bounded alert dossiers and compare compact prior-run snapshots."""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import polars as pl
from app.ml.evidence import blind_spots, build_ledger
from app.ml.explain import AlertExplanation, explain_top_k
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.sufficiency import compute_sufficiency

DISCLAIMER = "investigative lead, not proof; correlation is not identity"
BASELINE_FEATURES = (
    "transaction_count", "total_input_amount", "activity_duration_seconds",
    "amount_fragmentation_score",
)


def _txids_for(addresses: list[str], paths: dict[str, Path]) -> dict[str, list[str]]:
    if not addresses:
        return {}
    frames = [
        pl.scan_parquet(paths[name]).filter(pl.col("wallet_address").is_in(addresses))
        .select("wallet_address", "txid")
        for name in ("tx_inputs", "tx_outputs")
    ]
    rows = pl.concat(frames).unique().collect()
    result: dict[str, list[str]] = defaultdict(list)
    for address, txid in rows.iter_rows():
        result[str(address)].append(str(txid))
    return {address: sorted(set(values)) for address, values in result.items()}


def _correlations_for(addresses: list[str], path: Path) -> dict[str, list[dict[str, Any]]]:
    if not path.is_file() or not addresses:
        return {}
    rows = (
        pl.scan_parquet(path).filter(pl.col("wallet_address").is_in(addresses))
        .sort(["wallet_address", "rule_name", "target_id", "txid"])
        .group_by("wallet_address", maintain_order=True)
        .head(20).collect()
    )
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in rows.to_dicts():
        result[str(item["wallet_address"])].append(item)
    return result


def generate_details(
    leads: pl.DataFrame, features: pl.DataFrame, patterns: list[dict[str, Any]],
    paths: dict[str, Path], model_dir: Path | None, *, top_k: int,
    run_at: str,
) -> tuple[pl.DataFrame, list[dict[str, Any]], dict[str, Any]]:
    """Build saved top-K dossiers from actual source transaction IDs."""
    ordered = leads.sort(["priority_score", "wallet_address"], descending=[True, False]).head(top_k)
    addresses = ordered["wallet_address"].to_list()
    explanations, importance = explain_top_k(
        ordered, features, model_dir, paths["transactions"], top_k=top_k
    )
    txids = _txids_for(addresses, paths)
    correlation = _correlations_for(addresses, paths["correlations"])
    pattern_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pattern in patterns:
        for address in pattern.get("member_addresses") or []:
            if address in explanations:
                pattern_map[str(address)].append(pattern)
    baselines = {name: float(str(features[name].median() or 0)) for name in BASELINE_FEATURES}
    payloads = []
    snapshot: dict[str, Any] = {}
    for row in ordered.iter_rows(named=True):
        address = str(row["wallet_address"])
        ledger = build_ledger(row, txids.get(address, []), pattern_map.get(address, []),
                              correlation.get(address, []), baselines)
        coverage = sum(
            row.get(name) is not None for name in NUMERICAL_FEATURE_NAMES
        ) / len(NUMERICAL_FEATURE_NAMES)
        sufficient = compute_sufficiency(
            int(row["transaction_count"]), float(row.get("activity_duration_seconds") or 0) / 86400,
            coverage, int(row.get("network_observation_count") or 0), ledger.group_count(),
        )
        explanation: AlertExplanation = explanations[address]
        provenance = {
            "dataset_sha256": str(row["dataset_sha256"]),
            "parser_version": "schema_v2",
            "model_version": explanation.model_version or str(row["model_version"]),
            "model_file_sha256": explanation.model_file_sha256,
            "rule_versions": [str(row["correlation_rule_version"])],
            "run_id": str(row["run_id"]), "run_at": run_at,
            "data_source": str(row["data_source"]),
        }
        payload = {
            "explanation": explanation.model_dump(),
            "evidence_ledger": ledger.model_dump(),
            "sufficiency": sufficient.model_dump(),
            "blind_spots": [item.model_dump() for item in blind_spots(
                ledger, sufficient, str(provenance["data_source"])
            )],
            "provenance": provenance,
            "how_to_read_this": DISCLAIMER,
        }
        payloads.append({"wallet_address": address,
                         "payload_json": json.dumps(payload, sort_keys=True)})
        snapshot[address] = {
            "priority": float(row["priority_score"]), "tier": str(row["priority_tier"]),
            "top_features": {item.feature: item.shap
                             for item in explanation.top_contributions}
            or {item.feature: item.deviation_from_median
                for item in explanation.deviation_explanation},
            "evidence_ids": ledger.item_ids(),
        }
    table = pl.DataFrame(payloads, schema={"wallet_address": pl.String,
                                           "payload_json": pl.String})
    return table, importance, {"run_id": str(ordered["run_id"][0]), "wallets": snapshot}


def compare_snapshots(previous: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    """Explain priority, feature and evidence changes without retaining raw data."""
    if previous is None:
        return {"previous_run_id": None, "current_run_id": current["run_id"], "changes": {}}
    changes: dict[str, Any] = {}
    for address, now in current["wallets"].items():
        before = previous.get("wallets", {}).get(address)
        if before is None:
            continue
        old_ids, new_ids = set(before["evidence_ids"]), set(now["evidence_ids"])
        old_values = before["top_features"]
        new_values = now["top_features"]
        if isinstance(old_values, list):
            old_values = {str(name): 0.0 for name in old_values}
        if isinstance(new_values, list):
            new_values = {str(name): 0.0 for name in new_values}
        old_features, new_features = set(old_values), set(new_values)
        movements = sorted((
            {"feature": name, "previous": float(old_values.get(name, 0)),
             "current": float(new_values.get(name, 0)),
             "delta": float(new_values.get(name, 0) - old_values.get(name, 0))}
            for name in old_features | new_features
        ), key=lambda item: (-abs(item["delta"]), item["feature"]))[:8]
        changed = before["priority"] != now["priority"] or before["tier"] != now["tier"]
        appeared = sorted(new_ids - old_ids)[:20]
        disappeared = sorted(old_ids - new_ids)[:20]
        explanation = (
            f"Priority moved from {before['priority']:.2f} to {now['priority']:.2f}; "
            f"tier moved from {before['tier']} to {now['tier']}."
            if changed else "Priority and tier are unchanged from the previous run."
        )
        if changed and movements:
            leader = movements[0]
            explanation += (
                f" Largest feature movement: {leader['feature']} "
                f"({leader['delta']:+.3f})."
            )
        if changed:
            explanation += (
                f" Evidence appeared: {', '.join(appeared[:3]) if appeared else 'none'}; "
                f"disappeared: {', '.join(disappeared[:3]) if disappeared else 'none'}."
            )
        changes[address] = {
            "status": "changed" if changed else "unchanged",
            "previous_run_id": previous["run_id"], "current_run_id": current["run_id"],
            "previous_priority": before["priority"], "current_priority": now["priority"],
            "previous_tier": before["tier"], "current_tier": now["tier"],
            "feature_movements": movements,
            "features_appeared": sorted(new_features - old_features)[:8],
            "features_disappeared": sorted(old_features - new_features)[:8],
            "evidence_appeared": appeared,
            "evidence_disappeared": disappeared,
            "explanation": explanation,
        }
    return {"previous_run_id": previous["run_id"],
            "current_run_id": current["run_id"], "changes": changes}
