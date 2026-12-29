"""Validated API models for owned investigative cases and immutable evidence."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CaseSnapshot(BaseModel):
    dataset_sha256: str
    parser_version: str
    model_version: str
    model_file_sha256: str | None = None
    rule_versions: list[str] = Field(max_length=16)
    run_id: str
    run_at: str
    data_source: str


class CaseLeadSnapshot(BaseModel):
    lead_id: str
    alert_id: str
    wallet_address: str
    snapshot_sha256: str
    detail: dict[str, Any]
    added_by: str
    created_at: str


class CaseNote(BaseModel):
    note_id: str
    author_id: str
    body: str
    created_at: str


class CaseDecision(BaseModel):
    decision_id: str
    lead_id: str | None
    actor_id: str
    decision: Literal["confirm", "reject", "annotate"]
    body: str
    created_at: str


class CaseSummary(BaseModel):
    case_id: str
    title: str
    description: str
    owner_id: str
    assigned_user_ids: list[str] = Field(max_length=50)
    snapshot: CaseSnapshot
    snapshot_sha256: str
    created_at: str
    updated_at: str
    lead_count: int
    note_count: int
    decision_count: int


class CaseDetail(CaseSummary):
    leads: list[CaseLeadSnapshot] = Field(max_length=50)
    notes: list[CaseNote] = Field(max_length=200)
    decisions: list[CaseDecision] = Field(max_length=500)


class CasePage(BaseModel):
    total: int
    cases: list[CaseSummary]


class CaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    alert_id: str = Field(min_length=1, max_length=128)
    assigned_user_ids: list[str] = Field(default_factory=list, max_length=50)


class CaseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)


class CaseLeadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(min_length=1, max_length=128)


class CaseNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)


class CaseDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "reject", "annotate"]
    lead_id: str | None = Field(default=None, max_length=64)
    body: str = Field(default="", max_length=2000)


class CaseAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=64)
