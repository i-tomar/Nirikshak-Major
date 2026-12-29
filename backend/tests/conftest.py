"""Compatibility identity for legacy API tests; auth-specific tests opt out."""

import pytest
from app.main import app
from app.security.auth import Principal, get_current_user


@pytest.fixture(autouse=True)
def legacy_api_test_identity(tmp_path, monkeypatch):
    """Keep earlier route tests isolated from Phase 8's production auth boundary."""
    monkeypatch.setenv("NIRIKSHAK_SECURITY_DIR", str(tmp_path / "security"))
    previous = app.dependency_overrides.get(get_current_user)
    app.dependency_overrides[get_current_user] = lambda: Principal(
        "test-analyst", "test-analyst", "analyst"
    )
    yield
    if previous is None:
        app.dependency_overrides.pop(get_current_user, None)
    else:
        app.dependency_overrides[get_current_user] = previous
