"""Validated, monotone evidence sufficiency independent of risk priority."""

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

CONFIG = Path(__file__).resolve().parents[2] / "config" / "sufficiency.json"
GROUPS = 3


class Sufficiency(BaseModel):
    score: float = Field(ge=0, le=1)
    label: Literal["LOW", "MEDIUM", "HIGH"]
    components: dict[str, float]


def settings(path: Path = CONFIG) -> dict[str, Any]:
    """Reject incomplete, nonfinite or out-of-range local configuration."""
    values = json.loads(path.read_text(encoding="utf-8"))
    if set(values) != {
        "transaction_saturation", "history_days_saturation",
        "network_observation_saturation", "weights", "medium_threshold",
        "high_threshold", "one_transaction_cap",
    }:
        raise ValueError("Invalid sufficiency settings")
    weights = values["weights"]
    if not isinstance(weights, dict) or set(weights) != {
        "transactions", "history", "features", "network", "groups"
    }:
        raise ValueError("Invalid sufficiency weights")
    if any(type(values[name]) is not int or not 1 <= values[name] <= 1_000_000 for name in (
        "transaction_saturation", "history_days_saturation",
        "network_observation_saturation",
    )):
        raise ValueError("Invalid sufficiency saturation")
    if any(type(value) not in (int, float) or not 0 <= value <= 1 for value in weights.values()):
        raise ValueError("Invalid sufficiency weight")
    if abs(sum(weights.values()) - 1) > 1e-9:
        raise ValueError("Sufficiency weights must sum to one")
    if any(type(values[name]) not in (int, float) or not 0 <= values[name] <= 1
           for name in ("medium_threshold", "high_threshold", "one_transaction_cap")):
        raise ValueError("Invalid sufficiency threshold")
    if not 0 < values["one_transaction_cap"] < values["medium_threshold"] < values["high_threshold"] < 1:
        raise ValueError("Sufficiency thresholds are out of order")
    return values


def compute_sufficiency(
    transaction_count: int,
    history_span_days: float,
    feature_coverage: float,
    network_observation_count: int,
    independent_groups: int,
    config: dict[str, Any] | None = None,
) -> Sufficiency:
    """Use saturating evidence components and a sparse-wallet ceiling."""
    if (transaction_count < 0 or history_span_days < 0 or not 0 <= feature_coverage <= 1
            or network_observation_count < 0 or not 0 <= independent_groups <= GROUPS):
        raise ValueError("Invalid sufficiency input")
    config = config or settings()
    components = {
        "transactions": min(transaction_count / config["transaction_saturation"], 1.0),
        "history": min(history_span_days / config["history_days_saturation"], 1.0),
        "features": feature_coverage,
        "network": min(network_observation_count / config["network_observation_saturation"], 1.0),
        "groups": independent_groups / GROUPS,
    }
    raw = sum(components[name] * config["weights"][name] for name in components)
    score = min(raw, config["one_transaction_cap"]) if transaction_count <= 1 else raw
    label: Literal["LOW", "MEDIUM", "HIGH"] = (
        "HIGH" if score >= config["high_threshold"]
        else "MEDIUM" if score >= config["medium_threshold"] else "LOW"
    )
    return Sufficiency(score=round(score, 6), label=label, components=components)
