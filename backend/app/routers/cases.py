"""Authenticated case management with immutable lead snapshots and PDF exports."""

import hashlib
import html
import io
import json
import re
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from app.routers.alerts import get_alert_detail
from app.schemas.analysis import AlertDetailResponse
from app.schemas.cases import (
    CaseAssignmentRequest,
    CaseCreateRequest,
    CaseDecision,
    CaseDecisionRequest,
    CaseDetail,
    CaseLeadRequest,
    CaseLeadSnapshot,
    CaseNote,
    CaseNoteRequest,
    CasePage,
    CaseSnapshot,
    CaseSummary,
    CaseUpdateRequest,
)
from app.security.audit import append_event
from app.security.auth import Principal, get_current_user, require_roles
from app.security.input_safety import (
    neutralize_spreadsheet_formula,
    require_case_access,
)
from app.security.storage import connect
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import ValidationError
from reportlab.lib.pagesizes import letter  # type: ignore[import-untyped]
from reportlab.lib.styles import getSampleStyleSheet  # type: ignore[import-untyped]
from reportlab.lib.units import inch  # type: ignore[import-untyped]
from reportlab.pdfgen import canvas  # type: ignore[import-untyped]
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer  # type: ignore[import-untyped]

router = APIRouter()

_MAX_CASE_LEADS = 50
_MAX_CASE_NOTES = 200
_MAX_CASE_DECISIONS = 500
_MAX_CASE_ASSIGNMENTS = 50
_MAX_EXPORT_BYTES = 5_000_000


def _case_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Case not found")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _verified_json_snapshot(raw: str, expected_sha256: str) -> Any:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500, detail="Stored case evidence integrity check failed"
        ) from exc
    actual = _sha256(_canonical_json(value).encode("utf-8"))
    if actual != expected_sha256:
        raise HTTPException(
            status_code=500, detail="Stored case evidence integrity check failed"
        )
    return value


def _case_row(connection: sqlite3.Connection, case_id: str) -> sqlite3.Row:
    if not 1 <= len(case_id) <= 64:
        raise _case_not_found()
    row = connection.execute(
        "SELECT * FROM cases WHERE case_id = ? AND deleted_at IS NULL",
        (case_id,),
    ).fetchone()
    if row is None:
        raise _case_not_found()
    return row


def _assigned_users(connection: sqlite3.Connection, case_id: str) -> list[str]:
    rows = connection.execute(
        "SELECT user_id FROM case_assignments WHERE case_id = ? ORDER BY user_id",
        (case_id,),
    ).fetchall()
    return [str(row["user_id"]) for row in rows]


def _require_access(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    principal: Principal,
) -> None:
    require_case_access(
        principal.user_id,
        str(row["owner_id"]),
        set(_assigned_users(connection, str(row["case_id"]))),
    )


def _summary(connection: sqlite3.Connection, row: sqlite3.Row) -> CaseSummary:
    counts = connection.execute(
        """SELECT
             (SELECT COUNT(*) FROM case_leads WHERE case_id = ?) AS lead_count,
             (SELECT COUNT(*) FROM case_notes WHERE case_id = ?) AS note_count,
             (SELECT COUNT(*) FROM case_decisions WHERE case_id = ?) AS decision_count""",
        (row["case_id"], row["case_id"], row["case_id"]),
    ).fetchone()
    return CaseSummary(
        case_id=str(row["case_id"]),
        title=str(row["title"]),
        description=str(row["description"]),
        owner_id=str(row["owner_id"]),
        assigned_user_ids=_assigned_users(connection, str(row["case_id"])),
        snapshot=CaseSnapshot.model_validate(
            _verified_json_snapshot(row["snapshot_json"], row["snapshot_sha256"])
        ),
        snapshot_sha256=str(row["snapshot_sha256"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        lead_count=int(counts["lead_count"]),
        note_count=int(counts["note_count"]),
        decision_count=int(counts["decision_count"]),
    )


def _detail(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    principal: Principal,
) -> CaseDetail:
    _require_access(connection, row, principal)
    summary = _summary(connection, row)
    lead_rows = connection.execute(
        "SELECT lead_id, alert_id, wallet_address, snapshot_sha256, snapshot_json, "
        "added_by, created_at FROM case_leads WHERE case_id = ? ORDER BY created_at, lead_id",
        (row["case_id"],),
    ).fetchall()
    note_rows = connection.execute(
        "SELECT note_id, author_id, body, created_at FROM case_notes "
        "WHERE case_id = ? ORDER BY created_at, note_id",
        (row["case_id"],),
    ).fetchall()
    decision_rows = connection.execute(
        "SELECT decision_id, lead_id, actor_id, decision, body, created_at "
        "FROM case_decisions WHERE case_id = ? ORDER BY created_at, decision_id",
        (row["case_id"],),
    ).fetchall()
    return CaseDetail(
        **summary.model_dump(),
        leads=[
            CaseLeadSnapshot(
                lead_id=str(item["lead_id"]),
                alert_id=str(item["alert_id"]),
                wallet_address=str(item["wallet_address"]),
                snapshot_sha256=str(item["snapshot_sha256"]),
                detail=_verified_json_snapshot(
                    item["snapshot_json"], item["snapshot_sha256"]
                ),
                added_by=str(item["added_by"]),
                created_at=str(item["created_at"]),
            )
            for item in lead_rows
        ],
        notes=[CaseNote.model_validate(dict(item)) for item in note_rows],
        decisions=[CaseDecision.model_validate(dict(item)) for item in decision_rows],
    )


def _lead_snapshot(alert_id: str) -> tuple[AlertDetailResponse, CaseSnapshot, str, str]:
    try:
        detail = get_alert_detail(alert_id.strip())
    except HTTPException as exc:
        raise HTTPException(
            status_code=404, detail="Investigative lead not found"
        ) from exc
    provenance = detail.provenance
    try:
        snapshot = CaseSnapshot.model_validate(provenance.model_dump())
    except ValidationError as exc:
        raise HTTPException(
            status_code=409, detail="Lead provenance is incomplete"
        ) from exc
    required = (
        snapshot.dataset_sha256,
        snapshot.parser_version,
        snapshot.model_version,
        snapshot.run_id,
        snapshot.run_at,
        snapshot.data_source,
    )
    if not all(required) or not snapshot.rule_versions:
        raise HTTPException(status_code=409, detail="Lead provenance is incomplete")
    if not re.fullmatch(r"[a-f0-9]{64}", snapshot.dataset_sha256):
        raise HTTPException(status_code=409, detail="Lead provenance is invalid")
    snapshot_sha256 = _sha256(_canonical_json(snapshot.model_dump(mode="json")).encode("utf-8"))
    detail_json = _canonical_json(detail.model_dump(mode="json"))
    detail_sha256 = _sha256(detail_json.encode("utf-8"))
    return detail, snapshot, snapshot_sha256, detail_sha256


def _insert_lead(
    connection: sqlite3.Connection,
    case_id: str,
    alert_id: str,
    detail: AlertDetailResponse,
    detail_sha256: str,
    actor_id: str,
) -> str:
    lead_id = uuid4().hex
    connection.execute(
        "INSERT INTO case_leads "
        "(lead_id, case_id, alert_id, wallet_address, snapshot_json, snapshot_sha256, "
        "added_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            lead_id,
            case_id,
            detail.alert_id,
            detail.wallet_address,
            _canonical_json(detail.model_dump(mode="json")),
            detail_sha256,
            actor_id,
            _now(),
        ),
    )
    append_event(
        "case.lead_pinned",
        actor_id=actor_id,
        target_ref=case_id,
        connection=connection,
    )
    return lead_id


def _validate_assignments(
    connection: sqlite3.Connection,
    user_ids: list[str],
) -> None:
    if len(user_ids) > _MAX_CASE_ASSIGNMENTS:
        raise HTTPException(status_code=422, detail="Case assignment limit reached")
    if len(set(user_ids)) != len(user_ids):
        raise HTTPException(status_code=422, detail="Assigned users must be unique")
    for user_id in user_ids:
        row = connection.execute(
            "SELECT user_id FROM users WHERE user_id = ? AND enabled = 1",
            (user_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=422, detail="Assigned user is unavailable")


@router.get("", response_model=CasePage)
def list_cases(
    principal: Annotated[Principal, Depends(get_current_user)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
) -> CasePage:
    with connect() as connection:
        total = connection.execute(
            "SELECT COUNT(*) AS count FROM cases WHERE deleted_at IS NULL AND "
            "(owner_id = ? OR EXISTS (SELECT 1 FROM case_assignments ca "
            "WHERE ca.case_id = cases.case_id AND ca.user_id = ?))",
            (principal.user_id, principal.user_id),
        ).fetchone()["count"]
        rows = connection.execute(
            "SELECT * FROM cases WHERE deleted_at IS NULL AND "
            "(owner_id = ? OR EXISTS (SELECT 1 FROM case_assignments ca "
            "WHERE ca.case_id = cases.case_id AND ca.user_id = ?)) "
            "ORDER BY updated_at DESC, case_id LIMIT ? OFFSET ?",
            (principal.user_id, principal.user_id, limit, offset),
        ).fetchall()
        append_event(
            "case.listed",
            actor_id=principal.user_id,
            connection=connection,
        )
        return CasePage(
            total=int(total),
            cases=[_summary(connection, row) for row in rows],
        )


@router.post("", response_model=CaseDetail, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreateRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseDetail:
    detail, snapshot, snapshot_sha256, detail_sha256 = _lead_snapshot(payload.alert_id)
    if not payload.title.strip():
        raise HTTPException(status_code=422, detail="Case title cannot be blank")
    case_id = uuid4().hex
    created_at = _now()
    snapshot_json = _canonical_json(snapshot.model_dump(mode="json"))
    with connect() as connection:
        _validate_assignments(connection, payload.assigned_user_ids)
        connection.execute(
            "INSERT INTO cases (case_id, owner_id, title, description, snapshot_json, "
            "snapshot_sha256, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                case_id,
                principal.user_id,
                payload.title.strip(),
                payload.description.strip(),
                snapshot_json,
                snapshot_sha256,
                created_at,
                created_at,
            ),
        )
        for user_id in payload.assigned_user_ids:
            connection.execute(
                "INSERT INTO case_assignments (case_id, user_id, assigned_at) VALUES (?, ?, ?)",
                (case_id, user_id, created_at),
            )
        _insert_lead(
            connection, case_id, payload.alert_id, detail, detail_sha256, principal.user_id
        )
        append_event(
            "case.created",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
        return _detail(connection, _case_row(connection, case_id), principal)


@router.get("/{case_id}", response_model=CaseDetail)
def get_case(
    case_id: str,
    principal: Annotated[Principal, Depends(get_current_user)],
) -> CaseDetail:
    with connect() as connection:
        row = _case_row(connection, case_id)
        case = _detail(connection, row, principal)
        append_event(
            "case.viewed",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
        return case


@router.patch("/{case_id}", response_model=CaseDetail)
def update_case(
    case_id: str,
    payload: CaseUpdateRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseDetail:
    if not payload.model_fields_set or (
        payload.title is None and payload.description is None
    ):
        raise HTTPException(status_code=422, detail="At least one field is required")
    if payload.title is not None and not payload.title.strip():
        raise HTTPException(status_code=422, detail="Case title cannot be blank")
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        if principal.user_id != row["owner_id"] and principal.role != "admin":
            raise HTTPException(status_code=403, detail="Only the case owner may edit it")
        connection.execute(
            "UPDATE cases SET title = COALESCE(?, title), "
            "description = COALESCE(?, description), updated_at = ? WHERE case_id = ?",
            (
                payload.title.strip() if payload.title is not None else None,
                payload.description.strip()
                if payload.description is not None
                else None,
                _now(),
                case_id,
            ),
        )
        append_event(
            "case.updated",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
        return _detail(connection, _case_row(connection, case_id), principal)


@router.delete("/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_case(
    case_id: str,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> Response:
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        if principal.user_id != row["owner_id"] and principal.role != "admin":
            raise HTTPException(status_code=403, detail="Only the case owner may delete it")
        deleted_at = _now()
        connection.execute(
            "UPDATE cases SET deleted_at = ?, updated_at = ? WHERE case_id = ?",
            (deleted_at, deleted_at, case_id),
        )
        append_event(
            "case.deleted",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{case_id}/leads", response_model=CaseLeadSnapshot, status_code=201)
def pin_lead(
    case_id: str,
    payload: CaseLeadRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseLeadSnapshot:
    detail, snapshot, _, detail_sha256 = _lead_snapshot(payload.alert_id)
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        stored_snapshot = _verified_json_snapshot(
            row["snapshot_json"], row["snapshot_sha256"]
        )
        if snapshot.model_dump(mode="json") != stored_snapshot:
            raise HTTPException(
                status_code=409,
                detail="Lead provenance differs from the case's immutable snapshot",
            )
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM case_leads WHERE case_id = ?",
            (case_id,),
        ).fetchone()["count"]
        if int(count) >= _MAX_CASE_LEADS:
            raise HTTPException(status_code=409, detail="Case lead limit reached")
        try:
            lead_id = _insert_lead(
                connection, case_id, payload.alert_id, detail, detail_sha256, principal.user_id
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Lead is already pinned") from exc
        saved = connection.execute(
            "SELECT * FROM case_leads WHERE lead_id = ?", (lead_id,)
        ).fetchone()
        connection.execute(
            "UPDATE cases SET updated_at = ? WHERE case_id = ?", (_now(), case_id)
        )
        return CaseLeadSnapshot(
            lead_id=lead_id,
            alert_id=str(saved["alert_id"]),
            wallet_address=str(saved["wallet_address"]),
            snapshot_sha256=str(saved["snapshot_sha256"]),
            detail=json.loads(saved["snapshot_json"]),
            added_by=str(saved["added_by"]),
            created_at=str(saved["created_at"]),
        )


@router.post("/{case_id}/notes", response_model=CaseNote, status_code=201)
def add_note(
    case_id: str,
    payload: CaseNoteRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseNote:
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Note cannot be blank")
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM case_notes WHERE case_id = ?",
            (case_id,),
        ).fetchone()["count"]
        if int(count) >= _MAX_CASE_NOTES:
            raise HTTPException(status_code=409, detail="Case note limit reached")
        note_id = uuid4().hex
        created_at = _now()
        connection.execute(
            "INSERT INTO case_notes (note_id, case_id, author_id, body, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (note_id, case_id, principal.user_id, body, created_at),
        )
        connection.execute(
            "UPDATE cases SET updated_at = ? WHERE case_id = ?", (created_at, case_id)
        )
        append_event(
            "case.note_added",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
        return CaseNote(
            note_id=note_id, author_id=principal.user_id, body=body, created_at=created_at
        )


@router.post("/{case_id}/decisions", response_model=CaseDecision, status_code=201)
def add_decision(
    case_id: str,
    payload: CaseDecisionRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseDecision:
    body = payload.body.strip()
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        if payload.lead_id is not None:
            pinned = connection.execute(
                "SELECT lead_id FROM case_leads WHERE lead_id = ? AND case_id = ?",
                (payload.lead_id, case_id),
            ).fetchone()
            if pinned is None:
                raise HTTPException(status_code=404, detail="Pinned lead not found")
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM case_decisions WHERE case_id = ?",
            (case_id,),
        ).fetchone()["count"]
        if int(count) >= _MAX_CASE_DECISIONS:
            raise HTTPException(status_code=409, detail="Case decision limit reached")
        decision_id = uuid4().hex
        created_at = _now()
        connection.execute(
            "INSERT INTO case_decisions "
            "(decision_id, case_id, lead_id, actor_id, decision, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                decision_id,
                case_id,
                payload.lead_id,
                principal.user_id,
                payload.decision,
                body,
                created_at,
            ),
        )
        connection.execute(
            "UPDATE cases SET updated_at = ? WHERE case_id = ?", (created_at, case_id)
        )
        append_event(
            "case.decision_added",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
        return CaseDecision(
            decision_id=decision_id,
            lead_id=payload.lead_id,
            actor_id=principal.user_id,
            decision=payload.decision,
            body=body,
            created_at=created_at,
        )


@router.post("/{case_id}/assignments", response_model=CaseDetail)
def assign_user(
    case_id: str,
    payload: CaseAssignmentRequest,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseDetail:
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        if principal.user_id != row["owner_id"] and principal.role != "admin":
            raise HTTPException(status_code=403, detail="Only the case owner may assign users")
        _validate_assignments(connection, [payload.user_id])
        assigned_count = connection.execute(
            "SELECT COUNT(*) AS count FROM case_assignments WHERE case_id = ?",
            (case_id,),
        ).fetchone()["count"]
        already_assigned = payload.user_id in _assigned_users(connection, case_id)
        if int(assigned_count) >= _MAX_CASE_ASSIGNMENTS and not already_assigned:
            raise HTTPException(status_code=409, detail="Case assignment limit reached")
        assigned = connection.execute(
            "INSERT OR IGNORE INTO case_assignments (case_id, user_id, assigned_at) "
            "VALUES (?, ?, ?)",
            (case_id, payload.user_id, _now()),
        )
        if assigned.rowcount:
            updated_at = _now()
            connection.execute(
                "UPDATE cases SET updated_at = ? WHERE case_id = ?",
                (updated_at, case_id),
            )
            append_event(
                "case.user_assigned",
                actor_id=principal.user_id,
                target_ref=case_id,
                connection=connection,
            )
        return _detail(connection, _case_row(connection, case_id), principal)


@router.delete("/{case_id}/assignments/{user_id}", response_model=CaseDetail)
def unassign_user(
    case_id: str,
    user_id: str,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> CaseDetail:
    with connect() as connection:
        row = _case_row(connection, case_id)
        _require_access(connection, row, principal)
        if principal.user_id != row["owner_id"] and principal.role != "admin":
            raise HTTPException(status_code=403, detail="Only the case owner may assign users")
        removed = connection.execute(
            "DELETE FROM case_assignments WHERE case_id = ? AND user_id = ?",
            (case_id, user_id),
        )
        if removed.rowcount:
            updated_at = _now()
            connection.execute(
                "UPDATE cases SET updated_at = ? WHERE case_id = ?",
                (updated_at, case_id),
            )
            append_event(
                "case.user_unassigned",
                actor_id=principal.user_id,
                target_ref=case_id,
                connection=connection,
            )
        return _detail(connection, _case_row(connection, case_id), principal)


def _pdf_paragraph(text: object, style_name: str = "BodyText") -> Paragraph:
    safe = neutralize_spreadsheet_formula(text)
    escaped = html.escape(safe).replace("\r\n", "\n").replace("\n", "<br/>")
    return Paragraph(escaped, getSampleStyleSheet()[style_name])


def _invariant_canvas(*args: Any, **kwargs: Any) -> canvas.Canvas:
    kwargs["invariant"] = 1
    return canvas.Canvas(*args, **kwargs)


def _case_pdf(case: CaseDetail) -> bytes:
    output = io.BytesIO()
    story = [
        _pdf_paragraph("NIRIKSHAK case report", "Title"),
        _pdf_paragraph("investigative lead — not proof"),
        Spacer(1, 0.15 * inch),
        _pdf_paragraph(case.title, "Heading1"),
        _pdf_paragraph(case.description or "No case description."),
        _pdf_paragraph(f"Case ID: {case.case_id}"),
        _pdf_paragraph(f"Owner: {case.owner_id}"),
        _pdf_paragraph(f"Data source: {case.snapshot.data_source}"),
        _pdf_paragraph(f"Dataset SHA-256: {case.snapshot.dataset_sha256}"),
        _pdf_paragraph(f"Snapshot SHA-256: {case.snapshot_sha256}"),
        _pdf_paragraph(f"Parser version: {case.snapshot.parser_version}"),
        _pdf_paragraph(f"Model version: {case.snapshot.model_version}"),
        _pdf_paragraph(f"Rule versions: {', '.join(case.snapshot.rule_versions)}"),
        _pdf_paragraph(f"Run ID: {case.snapshot.run_id}"),
        _pdf_paragraph(f"Run time: {case.snapshot.run_at}"),
        _pdf_paragraph(
            "This report records an investigative lead and its source context. "
            "Correlation does not establish identity or guilt. Recorded decisions "
            "are retained for later evaluation and do not train or alter the models."
        ),
        Spacer(1, 0.15 * inch),
        _pdf_paragraph(f"Pinned leads ({len(case.leads)})", "Heading2"),
    ]
    for lead in case.leads:
        detail = lead.detail
        story.extend(
            [
                _pdf_paragraph(
                    f"{lead.wallet_address} · priority {detail.get('risk_score', 'unavailable')} "
                    f"· confidence {detail.get('confidence', 'unavailable')}",
                    "Heading3",
                ),
                _pdf_paragraph(f"Lead snapshot SHA-256: {lead.snapshot_sha256}"),
            ]
        )
        evidence = detail.get("evidence_ledger", {})
        for group in ("behavioural", "structural", "network_contextual"):
            for item in evidence.get(group, []):
                story.append(_pdf_paragraph(item.get("statement", "")))
    story.extend([Spacer(1, 0.15 * inch), _pdf_paragraph("Notes", "Heading2")])
    for note in case.notes:
        story.append(_pdf_paragraph(f"{note.created_at} · {note.author_id}: {note.body}"))
    if not case.notes:
        story.append(_pdf_paragraph("No notes."))
    story.extend([Spacer(1, 0.15 * inch), _pdf_paragraph("Decisions", "Heading2")])
    for decision in case.decisions:
        story.append(
            _pdf_paragraph(
                f"{decision.created_at} · {decision.actor_id} · {decision.decision}: "
                f"{decision.body or 'No comment'}"
            )
        )
    if not case.decisions:
        story.append(_pdf_paragraph("No decisions."))
    document = SimpleDocTemplate(
        output,
        pagesize=letter,
        title="NIRIKSHAK case report",
        author="NIRIKSHAK",
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
    )
    document.build(story, canvasmaker=_invariant_canvas)
    return output.getvalue()


@router.post("/{case_id}/export")
def export_case(
    case_id: str,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
) -> Response:
    with connect() as connection:
        row = _case_row(connection, case_id)
        case = _detail(connection, row, principal)
        pdf = _case_pdf(case)
        if len(pdf) > _MAX_EXPORT_BYTES:
            raise HTTPException(status_code=413, detail="Case export exceeds the size limit")
        digest = _sha256(pdf)
        connection.execute(
            "INSERT INTO case_exports "
            "(export_id, case_id, snapshot_sha256, pdf_sha256, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (uuid4().hex, case_id, case.snapshot_sha256, digest, _now()),
        )
        append_event(
            "case.exported",
            actor_id=principal.user_id,
            target_ref=case_id,
            connection=connection,
        )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="case-{case_id}.pdf"',
            "X-Content-SHA256": digest,
            "X-Case-Snapshot-SHA256": case.snapshot_sha256,
        },
    )
