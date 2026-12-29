"""Focused Phase 8 authentication, authorization, audit, and hardening tests."""

import secrets
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app.main import app
from app.routers import analysis
from app.security.audit import verify_chain
from app.security.auth import (
    LoginRateLimited,
    Role,
    authenticate,
    create_initial_admin,
    create_user,
    get_current_user,
    issue_token,
)
from app.security.input_safety import (
    neutralize_spreadsheet_formula,
    require_case_access,
)
from app.security.storage import connect, database_path
from fastapi import HTTPException
from fastapi.testclient import TestClient

TEST_PASSWORD = secrets.token_urlsafe(24)
WRONG_PASSWORD = secrets.token_urlsafe(24)


@pytest.fixture
def real_auth(legacy_api_test_identity, monkeypatch, tmp_path):
    """Exercise the actual token boundary rather than conftest's route-test identity."""
    monkeypatch.setenv("NIRIKSHAK_SECURITY_DIR", str(tmp_path / "security"))
    app.dependency_overrides.pop(get_current_user, None)


def _token(username: str, role: Role = "analyst") -> str:
    principal = create_user(username, TEST_PASSWORD, role)
    return issue_token(principal)


def test_health_and_login_are_public_but_api_and_root_require_tokens(real_auth):
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/health").status_code == 401
        protected_paths = (
            "/",
            "/api/stats",
            "/api/analysis/status",
            "/api/auth/me",
            "/api/auth/users",
            "/api/audit",
            "/api/audit/verify",
            "/api/datasets/active",
            "/api/alerts",
            "/api/graph/stats",
            "/api/investigations/wallet-fixture",
            "/api/clusters",
            "/api/correlations",
            "/api/model/metrics",
            "/api/patterns",
            "/api/cases",
        )
        for path in protected_paths:
            assert client.get(path).status_code == 401
        assert client.get("/api/analysis/status").headers["X-Content-Type-Options"] == "nosniff"


def test_argon_login_and_role_enforcement(real_auth):
    viewer_token = _token("viewer", "viewer")
    analyst_token = _token("analyst")
    with connect() as connection:
        password_hash = connection.execute(
            "SELECT password_hash FROM users WHERE username = 'analyst'"
        ).fetchone()["password_hash"]
    assert password_hash.startswith("$argon2id$")
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "analyst", "password": TEST_PASSWORD},
        )
        assert login.status_code == 200
        assert login.json()["token_type"] == "bearer"
        assert client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {analyst_token}"},
        ).json()["role"] == "analyst"
        denied = client.post(
            "/api/analysis/run",
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        assert denied.status_code == 403
        assert client.post(
            "/api/auth/users",
            headers={"Authorization": f"Bearer {analyst_token}"},
            json={
                "username": "attempted-admin",
                "password": TEST_PASSWORD,
                "role": "admin",
            },
        ).status_code == 403


def test_role_change_and_key_rotation_revoke_old_tokens(real_auth, tmp_path):
    admin = create_user("rotating-admin", TEST_PASSWORD, "admin")
    token = issue_token(admin)
    with TestClient(app) as client:
        changed = client.patch(
            f"/api/auth/users/{admin.user_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"role": "viewer"},
        )
        assert changed.status_code == 200
        assert client.get(
            "/api/audit", headers={"Authorization": f"Bearer {token}"}
        ).status_code == 403

    viewer_token = issue_token(
        create_user("key-rotation-viewer", TEST_PASSWORD, "viewer")
    )
    key_path = tmp_path / "security" / "jwt.key"
    key_path.write_bytes(secrets.token_bytes(48))
    with TestClient(app) as client:
        assert client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {viewer_token}"}
        ).status_code == 401


def test_disabled_and_forged_tokens_are_rejected(real_auth):
    token = _token("disabled")
    with connect() as connection:
        connection.execute("UPDATE users SET enabled = 0 WHERE username = 'disabled'")
    with TestClient(app) as client:
        assert client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
        ).status_code == 401
        assert client.get(
            "/api/auth/me", headers={"Authorization": "Bearer not-a-token"}
        ).status_code == 401


def test_login_lockout_and_audit_chain_detect_tampering(real_auth):
    create_user("locked-user", TEST_PASSWORD, "admin")
    for _ in range(5):
        assert authenticate("locked-user", WRONG_PASSWORD, "192.0.2.10") is None
    with pytest.raises(LoginRateLimited):
        authenticate("locked-user", TEST_PASSWORD, "192.0.2.10")
    assert verify_chain()["valid"] is True

    with sqlite3.connect(database_path()) as connection:
        connection.execute("DROP TRIGGER audit_events_no_update")
        connection.execute(
            "UPDATE audit_events SET action = 'tampered' WHERE sequence = 1"
        )
    assert verify_chain()["valid"] is False


def test_initial_admin_bootstrap_is_one_time(real_auth):
    first = create_initial_admin("first-admin", TEST_PASSWORD)
    assert first.role == "admin"
    assert verify_chain()["valid"] is True
    with pytest.raises(ValueError, match="already exists"):
        create_initial_admin("second-admin", TEST_PASSWORD)


def test_concurrent_initial_admin_bootstrap_creates_only_one_admin(real_auth):
    barrier = Barrier(2)

    def create_admin(username: str) -> str:
        barrier.wait()
        try:
            create_initial_admin(username, TEST_PASSWORD)
        except ValueError:
            return "rejected"
        return "created"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(
            executor.map(create_admin, ("concurrent-admin-1", "concurrent-admin-2"))
        )
    assert sorted(outcomes) == ["created", "rejected"]
    with connect() as connection:
        admin_count = connection.execute(
            "SELECT count(*) FROM users WHERE role = 'admin' AND enabled = 1"
        ).fetchone()[0]
    assert admin_count == 1


def test_login_rate_limit_returns_429(real_auth):
    with TestClient(app) as client:
        for _ in range(5):
            response = client.post(
                "/api/auth/login",
                json={"username": "absent", "password": WRONG_PASSWORD},
            )
            assert response.status_code == 401
        limited = client.post(
            "/api/auth/login",
            json={"username": "absent", "password": WRONG_PASSWORD},
        )
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "300"


def test_upload_rate_limit_returns_429(real_auth):
    token = _token("upload-analyst")
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        for _ in range(10):
            response = client.post(
                "/api/datasets/upload",
                headers=headers,
                files={"file": ("unsupported.txt", b"fixture", "text/plain")},
            )
            assert response.status_code == 400
        limited = client.post(
            "/api/datasets/upload",
            headers=headers,
            files={"file": ("unsupported.txt", b"fixture", "text/plain")},
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) > 0


def test_analysis_concurrency_limit(monkeypatch):
    assert analysis._ANALYSIS_SLOTS.acquire(blocking=False)
    monkeypatch.setattr(analysis, "has_normalized_data", lambda: True)
    try:
        with TestClient(app) as client:
            response = client.post("/api/analysis/run")
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "5"
    finally:
        analysis._ANALYSIS_SLOTS.release()


def test_admin_user_management_and_audit_endpoints(real_auth):
    admin = create_user("root-admin", TEST_PASSWORD, "admin")
    token = issue_token(admin)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        created = client.post(
            "/api/auth/users",
            headers=headers,
            json={
                "username": "new-analyst",
                "password": secrets.token_urlsafe(24),
                "role": "analyst",
            },
        )
        assert created.status_code == 201
        listed = client.get("/api/auth/users", headers=headers)
        assert {item["username"] for item in listed.json()} >= {"root-admin", "new-analyst"}
        audit_response = client.get("/api/audit", headers=headers)
        assert audit_response.status_code == 200
        assert TEST_PASSWORD not in audit_response.text
        assert token not in audit_response.text
        assert client.get("/api/audit/verify", headers=headers).json()["valid"] is True
        assert client.get(
            "/api/auth/users",
            headers={"Authorization": f"Bearer {_token('plain-viewer', 'viewer')}"},
        ).status_code == 403


def test_case_policy_formula_neutralization_and_unknown_write_fields():
    require_case_access("owner", "owner", set())
    require_case_access("assigned", "owner", {"assigned"})
    with pytest.raises(HTTPException) as denied:
        require_case_access("other", "owner", {"assigned"})
    assert denied.value.status_code == 404
    assert neutralize_spreadsheet_formula("=1+1") == "'=1+1"
    assert neutralize_spreadsheet_formula("  @SUM(A1)") == "'  @SUM(A1)"
    assert neutralize_spreadsheet_formula("ordinary text") == "ordinary text"
    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={
                "username": "missing",
                "password": WRONG_PASSWORD,
                "extra": "rejected",
            },
        ).status_code == 422


def test_application_routes_do_not_open_outbound_connections(monkeypatch):
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def reject_socket_network(sock, address, *args, **kwargs):
        if address[0] in {"127.0.0.1", "::1", "localhost"}:
            return original_connect(sock, address, *args, **kwargs)
        raise AssertionError("Unexpected outbound network connection")

    def reject_socket_network_ex(sock, address, *args, **kwargs):
        if address[0] in {"127.0.0.1", "::1", "localhost"}:
            return original_connect_ex(sock, address, *args, **kwargs)
        raise AssertionError("Unexpected outbound network connection")

    def reject_connection_network(address, *_args, **_kwargs):
        raise AssertionError(f"Unexpected outbound connection to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", reject_socket_network)
    monkeypatch.setattr(socket.socket, "connect_ex", reject_socket_network_ex)
    monkeypatch.setattr(socket, "create_connection", reject_connection_network)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
