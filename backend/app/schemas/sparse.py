"""Bounded API contract for sparse-wallet investigative context."""

from typing import Any, Literal

from app.ml.evidence import BlindSpot
from app.ml.sufficiency import Sufficiency
from pydantic import BaseModel, ConfigDict, Field


class ExpandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_hops: int = Field(default=2, ge=1, le=2, strict=True)
    max_nodes: int = Field(default=150, ge=1, le=150, strict=True)
    epsilon: float = Field(default=0.01, ge=0, le=1, strict=True)


class DNAResponse(BaseModel):
    vector: dict[str, float]
    percentiles: dict[str, float | None]
    nearest_pattern: str | None
    similarity: float | None = Field(default=None, ge=0, le=1)
    explanation: str = Field(max_length=400)


class AddedNeighbour(BaseModel):
    wallet: str = Field(max_length=128)
    via: str = Field(max_length=128)
    hop: int = Field(ge=1, le=2)
    edge_id: str = Field(max_length=256)
    evidence_type: Literal["direct", "inferred", "contextual"]
    relevance: float = Field(ge=0)
    priority_contribution: float = Field(ge=0, le=100)
    reason: str = Field(max_length=400)


class ExpansionLog(BaseModel):
    nodes_inspected: int = Field(ge=0, le=150)
    edges_inspected: int = Field(ge=0)
    useful_evidence_items_found: int = Field(ge=0, le=150)
    expansion_efficiency: float = Field(ge=0, le=1)
    stop_reason: Literal["hop_limit", "node_budget", "epsilon", "no_relevant_neighbors", "hub_cap", "sufficiency_not_low"]
    added_neighbors: list[AddedNeighbour] = Field(max_length=150)


class RemovalResult(BaseModel):
    edge_id: str = Field(max_length=256)
    priority_without: float = Field(ge=0, le=100)
    delta: float = Field(ge=0, le=100)
    tier_without: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]


class CounterfactualResult(BaseModel):
    original_priority: float = Field(ge=0, le=100)
    original_tier: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    removals: list[RemovalResult] = Field(max_length=10)
    all_top_k_without: float = Field(ge=0, le=100)
    all_top_k_delta: float = Field(ge=0, le=100)
    fragile: bool


class NextAction(BaseModel):
    action: str = Field(max_length=400)
    justification: str = Field(max_length=400)
    evidence_item_id: str = Field(max_length=256)


class SparseExpansionResponse(BaseModel):
    wallet: str = Field(max_length=128)
    dna: DNAResponse
    sufficiency_before: Sufficiency
    sufficiency_after: Sufficiency
    expansion_log: ExpansionLog
    previous_priority: float = Field(ge=0, le=100)
    new_priority: float = Field(ge=0, le=100)
    previous_tier: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    new_tier: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    counterfactual: CounterfactualResult
    fragile: bool
    next_best_actions: list[NextAction] = Field(max_length=5)
    blind_spots: list[BlindSpot] = Field(max_length=6)
    provenance: dict[str, Any]
    how_to_read_this: str
