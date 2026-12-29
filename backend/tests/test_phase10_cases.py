"""Phase 10 case ownership, immutable provenance, and deterministic export tests."""

import hashlib
import secrets
import sqlite3
import uuid

import pytest
from app.main import app
from app.routers import cases
from app.schemas.analysis import AlertDetailResponse, AlertProvenance
from app.security.audit import verify_chain
from app.security.auth import Role, create_user, get_current_user, issue_token
from app.security.storage import connect
from fastapi import HTTPException
from fastapi.testclient import TestClient

PASSWORD = secrets.token_urlsafe(24)


@pytest.fixture
def case_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("NIRIKSHAK_SECURITY_DIR", str(tmp_path / "security"))
    app.dependency_overrides.pop(get_current_user, None)


def _account(role: Role = "analyst") -> tuple[str, str]:
    principal = create_user(f"{role}-{uuid.uuid4().hex[:12]}", PASSWORD, role)
    return principal.user_id, issue_token(principal)


def _detail(
    *,
    alert_id: str = "alert-fixture",
    dataset_sha256: str = "a" * 64,
    run_id: str = "run-fixture",
) -> AlertDetailResponse:
    return AlertDetailResponse(
        alert_id=alert_id,
        rank=1,
        wallet_address="wallet-fixture",
        risk_score=71.5,
        risk_level="HIGH",
        anomaly_score=0.82,
        anomaly_percentile=91.0,
        subscores={},
        reasons=[],
        feature_metrics={},
        transaction_summary={},
        network_summary={},
        provenance=AlertProvenance(
            dataset_sha256=dataset_sha256,
            parser_version="schema_v2",
            model_version="3b-1",
            model_file_sha256="b" * 64,
            rule_versions=["2b-1"],
            run_id=run_id,
            run_at="2026-01-02T03:04:05Z",
            data_source="synthetic",
        ),
    )


def test_case_lifecycle_is_scoped_immutable_and_export_hash_is_stable(
    case_auth, monkeypatch
):
    _, owner_token = _account()
    viewer_id, viewer_token = _account("viewer")
    _, stranger_token = _account()
    monkeypatch.setattr(
        cases, "get_alert_detail", lambda alert_id: _detail(alert_id=alert_id)
    )
    with TestClient(app) as client:
        created = client.post(
            "/api/cases",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={
                "title": "Lead review",
                "description": "Review correlated activity",
                "alert_id": "alert-fixture",
                "assigned_user_ids": [viewer_id],
            },
        )
        assert created.status_code == 201, created.text
        case = created.json()
        case_id = case["case_id"]
        snapshot_hash = case["snapshot_sha256"]
        assert case["snapshot"]["data_source"] == "synthetic"
        assert case["leads"][0]["snapshot_sha256"] == hashlib.sha256(
            cases._canonical_json(
                _detail(alert_id="alert-fixture").model_dump(mode="json")
            ).encode("utf-8")
        ).hexdigest()
        pinned = client.post(
            f"/api/cases/{case_id}/leads",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"alert_id": "alert-second"},
        )
        assert pinned.status_code == 201
        pinned_lead_id = pinned.json()["lead_id"]

        note = client.post(
            f"/api/cases/{case_id}/notes",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"body": "=2+2 <script>text only</script>"},
        )
        assert note.status_code == 201
        decision = client.post(
            f"/api/cases/{case_id}/decisions",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={
                "decision": "annotate",
                "lead_id": case["leads"][0]["lead_id"],
                "body": "Retained for later evaluation only",
            },
        )
        assert decision.status_code == 201

        assert client.get(
            f"/api/cases/{case_id}",
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code == 200
        assert client.post(
            f"/api/cases/{case_id}/notes",
            headers={"Authorization": f"Bearer {viewer_token}"},
            json={"body": "viewer cannot write"},
        ).status_code == 403
        assert client.post(
            "/api/cases",
            headers={"Authorization": f"Bearer {viewer_token}"},
            json={"title": "Viewer cannot create", "alert_id": "alert-fixture"},
        ).status_code == 403
        assert client.get(
            f"/api/cases/{case_id}",
            headers={"Authorization": f"Bearer {stranger_token}"},
        ).status_code == 404
        assert client.get(
            "/api/cases/' OR 1=1 --",
            headers={"Authorization": f"Bearer {stranger_token}"},
        ).status_code == 404
        assert client.get(
            "/api/cases",
            headers={"Authorization": f"Bearer {stranger_token}"},
        ).json()["total"] == 0

        first_export = client.post(
            f"/api/cases/{case_id}/export",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        second_export = client.post(
            f"/api/cases/{case_id}/export",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert first_export.status_code == second_export.status_code == 200
        assert first_export.content == second_export.content
        assert first_export.headers["content-type"] == "application/pdf"
        digest = hashlib.sha256(first_export.content).hexdigest()
        assert first_export.headers["x-content-sha256"] == digest
        assert first_export.headers["x-case-snapshot-sha256"] == snapshot_hash

        with connect() as connection:
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(
                    "UPDATE cases SET snapshot_sha256 = ? WHERE case_id = ?",
                    ("0" * 64, case_id),
                )
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(
                    "UPDATE case_notes SET body = ? WHERE note_id = ?",
                    ("rewritten", note.json()["note_id"]),
                )
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(
                    "UPDATE case_leads SET wallet_address = ? WHERE lead_id = ?",
                    ("rewritten", pinned_lead_id),
                )
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(
                    "UPDATE case_decisions SET decision = ? WHERE decision_id = ?",
                    ("reject", decision.json()["decision_id"]),
                )
            export_row = connection.execute(
                "SELECT export_id FROM case_exports WHERE case_id = ? LIMIT 1",
                (case_id,),
            ).fetchone()
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(
                    "UPDATE case_exports SET pdf_sha256 = ? WHERE export_id = ?",
                    ("0" * 64, export_row["export_id"]),
                )
            assert connection.execute(
                "SELECT COUNT(*) FROM case_exports WHERE case_id = ?", (case_id,)
            ).fetchone()[0] == 2
            actions = {
                row["action"]
                for row in connection.execute("SELECT action FROM audit_events").fetchall()
            }
            assert {"case.created", "case.viewed", "case.exported"} <= actions
        assert verify_chain()["valid"] is True

        assert client.delete(
            f"/api/cases/{case_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code == 204
        assert client.get(
            f"/api/cases/{case_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code == 404


def test_case_rejects_incomplete_or_cross_run_lead_provenance(case_auth, monkeypatch):
    _, owner_token = _account()
    detail = _detail()
    monkeypatch.setattr(cases, "get_alert_detail", lambda _: detail)
    with TestClient(app) as client:
        created = client.post(
            "/api/cases",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"title": "Lead review", "alert_id": "alert-fixture"},
        )
        assert created.status_code == 201
        case_id = created.json()["case_id"]
        monkeypatch.setattr(
            cases, "get_alert_detail", lambda _: _detail(dataset_sha256="c" * 64)
        )
        mismatch = client.post(
            f"/api/cases/{case_id}/leads",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"alert_id": "other-run"},
        )
        assert mismatch.status_code == 409
        assert client.post(
            f"/api/cases/{case_id}/decisions",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"decision": "confirm", "lead_id": "not-pinned"},
        ).status_code == 404

    incomplete = _detail()
    incomplete.provenance.rule_versions = []
    monkeypatch.setattr(cases, "get_alert_detail", lambda _: incomplete)
    with TestClient(app) as client:
        denied = client.post(
            "/api/cases",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"title": "Missing provenance", "alert_id": "alert-fixture"},
        )
        assert denied.status_code == 409


def test_pdf_text_neutralizes_formulas_and_escapes_markup():
    formula = cases._pdf_paragraph("=1+1")
    markup = cases._pdf_paragraph("<script>not executable</script>")
    disclaimer = cases._pdf_paragraph("investigative lead — not proof")
    assert formula.getPlainText().startswith("'=")
    assert markup.getPlainText() == "<script>not executable</script>"
    assert disclaimer.getPlainText() == "investigative lead — not proof"
    with pytest.raises(HTTPException) as failure:
        cases._verified_json_snapshot('{"tampered":true}', "0" * 64)
    assert failure.value.status_code == 500
