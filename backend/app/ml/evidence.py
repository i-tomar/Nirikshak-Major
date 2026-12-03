"""Measurements shown in the alert and investigation endpoints."""

from typing import Any, Literal

from app.ml.sufficiency import Sufficiency
from pydantic import BaseModel, Field


class EvidenceReason(BaseModel):
    category: str
    feature: str
    value: float
    baseline: float
    explanation: str


LedgerGroup = Literal["Behavioural", "Structural", "Network/Contextual"]
EvidenceType = Literal["direct", "inferred", "contextual"]


class LedgerItem(BaseModel):
    id: str = Field(max_length=120)
    group: LedgerGroup
    statement: str = Field(max_length=400)
    value: float | str | None = None
    baseline: float | str | None = None
    evidence_type: EvidenceType
    source_txids: list[str] = Field(default_factory=list, max_length=20)
    confidence: float = Field(ge=0, le=1)
    reference: str
    caveat_codes: list[str] = Field(default_factory=list, max_length=8)


class EvidenceLedger(BaseModel):
    behavioural: list[LedgerItem] = Field(default_factory=list, max_length=12)
    structural: list[LedgerItem] = Field(default_factory=list, max_length=12)
    network_contextual: list[LedgerItem] = Field(default_factory=list, max_length=20)

    def group_count(self) -> int:
        return sum(bool(group) for group in (
            self.behavioural, self.structural, self.network_contextual
        ))

    def item_ids(self) -> list[str]:
        return [item.id for group in (
            self.behavioural, self.structural, self.network_contextual
        ) for item in group]


class BlindSpot(BaseModel):
    code: Literal[
        "POSSIBLE_VPN_TOR_OR_SHARED_IP", "COINJOIN_AMBIGUITY", "SPARSE_HISTORY",
        "NO_EXTERNAL_LABELS", "NO_KYC_ATTRIBUTION", "SIMULATED_NETWORK_LAYER",
    ]
    text: str
    reason: str


def build_ledger(
    row: dict[str, Any], txids: list[str], patterns: list[dict[str, Any]],
    correlations: list[dict[str, Any]], baselines: dict[str, float],
) -> EvidenceLedger:
    """Separate directly observed activity from inferred and contextual links."""
    known = set(txids)
    source = sorted(known)[:20]
    behavioural: list[LedgerItem] = []
    for feature, statement in (
        ("transaction_count", "Observed transaction activity differs from the dataset median."),
        ("total_input_amount", "Observed input amount differs from the dataset median."),
        ("activity_duration_seconds", "Observed activity span differs from the dataset median."),
        ("amount_fragmentation_score", "Observed output fragmentation is an investigative indicator."),
    ):
        if feature in row and source:
            behavioural.append(LedgerItem(
                id=f"behaviour:{feature}", group="Behavioural", statement=statement,
                value=float(row[feature]), baseline=baselines.get(feature),
                evidence_type="direct", source_txids=source, confidence=0.9,
                reference=f"feature:{feature}",
            ))
    structural: list[LedgerItem] = []
    if row.get("entity_cluster_id") is not None and source:
        structural.append(LedgerItem(
            id="structure:cluster", group="Structural",
            statement="Common-input clustering suggests a related wallet group.",
            value=str(row["entity_cluster_id"]), baseline=None,
            evidence_type="inferred", source_txids=source,
            confidence=0.65, reference="cluster:common_input",
        ))
    for pattern in sorted(patterns, key=lambda item: str(item["pattern_id"]))[:10]:
        member = sorted(known & set(pattern.get("member_txids") or []))[:20]
        if not member:
            continue
        kind = str(pattern["pattern_type"])
        structural.append(LedgerItem(
            id=f"pattern:{pattern['pattern_id']}", group="Structural",
            statement=f"{kind} pattern membership is an investigative indicator.",
            value=kind, baseline=None, evidence_type="inferred",
            source_txids=member, confidence=min(0.95, float(pattern["confidence"])),
            reference=f"pattern:{kind}",
        ))
    path = row.get("contributing_path")
    if isinstance(path, list) and path and source:
        structural.append(LedgerItem(
            id="structure:propagation", group="Structural",
            statement="A bounded graph path contributes to the propagated priority.",
            value=f"{row.get('min_hops_to_seed')} hops", baseline=None,
            evidence_type="inferred", source_txids=source[:1],
            confidence=0.5, reference="propagation:3b-1",
        ))
    network: list[LedgerItem] = []
    for index, link in enumerate(sorted(correlations, key=lambda item: (
        str(item.get("rule_name")), str(item.get("target_id")), str(item.get("txid"))
    ))[:20]):
        rule = str(link.get("rule_name", ""))
        txid = str(link.get("txid") or "")
        bound_txids = [txid] if txid in known else []
        exact = rule == "txid_join" and bool(link.get("is_direct"))
        caveat = str(link.get("caveat") or "")
        codes = [code for code in ("COMMON_INFRASTRUCTURE", "MANY_CANDIDATES") if code in caveat]
        if rule == "first_seen_relay":
            codes.append("FIRST_SEEN_RELAY")
        if rule in {"shared_ip", "shared_asn"}:
            codes.append("SHARED_INFRASTRUCTURE")
        network.append(LedgerItem(
            id=f"network:{index}:{rule}", group="Network/Contextual",
            statement=("A transaction ID was correlated with a network observation." if exact
                       else f"A {rule.replace('_', ' ')} link is a contextual indicator."),
            value=str(link.get("target_id") or ""), baseline=None,
            evidence_type="direct" if exact else "contextual",
            source_txids=bound_txids,
            confidence=min(1.0, max(0.0, float(link.get("confidence") or 0))),
            reference=f"correlation:{rule}:{link.get('rule_version', '')}",
            caveat_codes=codes,
        ))
    return EvidenceLedger(behavioural=behavioural, structural=structural[:12],
                          network_contextual=network)


def blind_spots(
    ledger: EvidenceLedger, sufficiency: Sufficiency, data_source: str,
) -> list[BlindSpot]:
    """Emit only caveats supported by the ledger, score or source label."""
    codes = {code for item in ledger.network_contextual for code in item.caveat_codes}
    result: list[BlindSpot] = []
    if codes & {"COMMON_INFRASTRUCTURE", "SHARED_INFRASTRUCTURE", "FIRST_SEEN_RELAY"}:
        result.append(BlindSpot(code="POSSIBLE_VPN_TOR_OR_SHARED_IP",
            text="Shared or masked network infrastructure may affect this correlation.",
            reason="A correlation carries a relay or shared-infrastructure caveat."))
    if any(item.reference == "pattern:coinjoin" for item in ledger.structural):
        result.append(BlindSpot(code="COINJOIN_AMBIGUITY",
            text="CoinJoin-like structure makes wallet grouping uncertain.",
            reason="A CoinJoin-like pattern includes a source transaction."))
    if sufficiency.label == "LOW":
        result.append(BlindSpot(code="SPARSE_HISTORY",
            text="Limited history reduces the evidence available for this lead.",
            reason="Evidence sufficiency is LOW."))
    result.extend([
        BlindSpot(code="NO_EXTERNAL_LABELS",
            text="No external verification labels support this alert.",
            reason="The wallet alert pipeline uses local observations only."),
        BlindSpot(code="NO_KYC_ATTRIBUTION",
            text="A blockchain address does not establish a real-world person.",
            reason="No identity records are present in the analysis data."),
    ])
    if "simulated_network" in data_source or data_source == "real_plus_simulated_network":
        result.append(BlindSpot(code="SIMULATED_NETWORK_LAYER",
            text="Network context here includes a simulated layer.",
            reason="The data source marks network observations as simulated."))
    return result
