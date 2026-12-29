"""Use real short-lived admin tokens in standalone phase verification scripts."""

import os
import secrets
import tempfile

from app.main import app
from app.security.auth import create_initial_admin, issue_token
from fastapi.testclient import TestClient

_SECURITY_DIRECTORY = tempfile.TemporaryDirectory(prefix="nirikshak-verifier-")
os.environ["NIRIKSHAK_SECURITY_DIR"] = _SECURITY_DIRECTORY.name
_ADMIN = create_initial_admin("phase-verifier", secrets.token_urlsafe(24))
_HEADERS = {"Authorization": f"Bearer {issue_token(_ADMIN)}"}


def auth_headers() -> dict[str, str]:
    """Return the verifier's in-memory bearer header without printing its token."""
    return dict(_HEADERS)


def authenticated_client() -> TestClient:
    """Create an in-process client authenticated as the temporary verifier admin."""
    client = TestClient(app)
    client.headers.update(_HEADERS)
    return client
