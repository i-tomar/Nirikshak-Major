"""Admin-only access to the tamper-evident audit ledger."""

from typing import Annotated

from app.security.audit import list_events, verify_chain
from app.security.auth import Principal, require_roles
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

router = APIRouter()


class AuditEvent(BaseModel):
    sequence: int
    occurred_at: str
    actor_id: str | None
    action: str
    target_ref: str | None
    event_hash: str


class AuditEventsResponse(BaseModel):
    events: list[AuditEvent]


class AuditVerificationResponse(BaseModel):
    valid: bool
    checked_events: int


@router.get("", response_model=AuditEventsResponse)
def get_audit_events(
    _: Annotated[Principal, Depends(require_roles("admin"))],
    limit: int = Query(default=100, ge=1, le=1000),
) -> AuditEventsResponse:
    return AuditEventsResponse(
        events=[AuditEvent.model_validate(item) for item in list_events(limit)]
    )


@router.get("/verify", response_model=AuditVerificationResponse)
def verify_audit_chain(
    _: Annotated[Principal, Depends(require_roles("admin"))],
) -> AuditVerificationResponse:
    return AuditVerificationResponse.model_validate(verify_chain())
