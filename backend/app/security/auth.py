"""Local Argon2id authentication and server-side role authorization."""

import os
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

import jwt
from app.security.audit import append_event
from app.security.storage import connect, security_directory
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, Header, HTTPException, Request, status

Role = Literal["admin", "analyst", "viewer"]
TOKEN_MINUTES = 15
LOCKOUT_SECONDS = 300
MAX_FAILED_ATTEMPTS = 5
PASSWORDS = PasswordHasher()
_DUMMY_PASSWORD_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))


class LoginRateLimited(Exception):
    """Raised when a source has exceeded the bounded login attempt rate."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    username: str
    role: Role


def _key_path() -> Path:
    configured = os.environ.get("NIRIKSHAK_JWT_KEY_FILE")
    return Path(configured).expanduser() if configured else security_directory() / "jwt.key"


def signing_key() -> bytes:
    """Load or atomically create the persistent signing key outside the repo."""
    path = _key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        key = path.read_bytes()
    else:
        key = secrets.token_bytes(48)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(key)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    if len(key) < 32:
        raise RuntimeError("JWT signing key must contain at least 32 bytes")
    return key


def create_user(
    username: str,
    password: str,
    role: Role,
    *,
    actor_id: str | None = None,
) -> Principal:
    """Create a local account after validating inputs and uniqueness."""
    normalized = _validated_username(username)
    _validate_password(password)
    with connect() as connection:
        principal = _insert_user(normalized, password, role, connection=connection)
        append_event(
            "auth.user_created",
            actor_id=actor_id,
            target_ref=principal.user_id,
            connection=connection,
        )
        return principal


def create_initial_admin(username: str, password: str) -> Principal:
    """Create the first administrator only, refusing repeat bootstrap attempts."""
    normalized = _validated_username(username)
    _validate_password(password)
    with connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute(
            "SELECT 1 FROM users WHERE role = 'admin' AND enabled = 1 LIMIT 1"
        ).fetchone():
            raise ValueError("An active administrator already exists")
        principal = _insert_user(normalized, password, "admin", connection=connection)
        append_event(
            "auth.admin_bootstrapped",
            actor_id=principal.user_id,
            target_ref=principal.user_id,
            connection=connection,
        )
        return principal


def _validated_username(username: str) -> str:
    normalized = username.strip().lower()
    if not normalized or len(normalized) > 80 or any(c.isspace() for c in normalized):
        raise ValueError("Username must be 1-80 non-space characters")
    return normalized


def _validate_password(password: str) -> None:
    if len(password) < 12 or len(password) > 1024:
        raise ValueError("Password must contain 12-1024 characters")


def _insert_user(
    normalized: str,
    password: str,
    role: Role,
    *,
    connection: sqlite3.Connection | None = None,
) -> Principal:
    user_id = uuid4().hex
    try:
        if connection is None:
            with connect() as owned_connection:
                owned_connection.execute(
                    "INSERT INTO users (user_id, username, password_hash, role) "
                    "VALUES (?, ?, ?, ?)",
                    (user_id, normalized, PASSWORDS.hash(password), role),
                )
        else:
            connection.execute(
                "INSERT INTO users (user_id, username, password_hash, role) "
                "VALUES (?, ?, ?, ?)",
                (user_id, normalized, PASSWORDS.hash(password), role),
            )
    except sqlite3.IntegrityError as exc:
        raise ValueError("Username already exists") from exc
    return Principal(user_id, normalized, role)


def issue_token(principal: Principal) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": principal.user_id,
            "role": principal.role,
            "iat": now,
            "exp": now + timedelta(minutes=TOKEN_MINUTES),
            "jti": uuid4().hex,
        },
        signing_key(),
        algorithm="HS256",
    )


def authenticate(username: str, password: str, client_ip: str | None) -> Principal | None:
    """Verify credentials with lockout and generic failure behavior."""
    normalized = username.strip().lower()[:80]
    client_hash = sha256((client_ip or "unknown").encode("utf-8")).hexdigest()
    now = time.time()
    with connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM login_throttle WHERE updated_at < ?",
            (now - LOCKOUT_SECONDS,),
        )
        throttle = connection.execute(
            "SELECT failed_attempts, locked_until, updated_at FROM login_throttle "
            "WHERE client_hash = ?",
            (client_hash,),
        ).fetchone()
        in_window = bool(
            throttle and throttle["updated_at"] >= now - LOCKOUT_SECONDS
        )
        ip_locked = bool(
            in_window and throttle["locked_until"] and throttle["locked_until"] > now
        )
        if ip_locked:
            raise LoginRateLimited
        row = connection.execute(
            "SELECT user_id, username, password_hash, role, enabled, failed_attempts, locked_until "
            "FROM users WHERE username = ?",
            (normalized,),
        ).fetchone()
        locked = bool(
            row and row["locked_until"] and row["locked_until"] > time.time()
        )
        password_hash = row["password_hash"] if row else _DUMMY_PASSWORD_HASH
        valid = False
        try:
            valid = PASSWORDS.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            valid = False
        if row is None or not row["enabled"] or locked or not valid:
            ip_attempts = (
                throttle["failed_attempts"] + 1
                if throttle and in_window
                else 1
            )
            ip_lock_until = (
                now + LOCKOUT_SECONDS
                if ip_attempts >= MAX_FAILED_ATTEMPTS
                else None
            )
            connection.execute(
                "INSERT INTO login_throttle "
                "(client_hash, failed_attempts, locked_until, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(client_hash) DO UPDATE SET "
                "failed_attempts = excluded.failed_attempts, "
                "locked_until = excluded.locked_until, updated_at = excluded.updated_at",
                (client_hash, ip_attempts, ip_lock_until, now),
            )
            if row and row["enabled"] and not locked:
                attempts = row["failed_attempts"] + 1
                lock_until = (
                    now + LOCKOUT_SECONDS
                    if attempts >= MAX_FAILED_ATTEMPTS
                    else None
                )
                connection.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE user_id = ?",
                    (attempts, lock_until, row["user_id"]),
                )
            target_hash = sha256(normalized.encode("utf-8")).hexdigest()[:16]
            append_event(
                "auth.login_failed",
                target_ref=target_hash,
                connection=connection,
            )
            return None
        if PASSWORDS.check_needs_rehash(password_hash):
            connection.execute(
                "UPDATE users SET password_hash = ? WHERE user_id = ?",
                (PASSWORDS.hash(password), row["user_id"]),
            )
        connection.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?",
            (row["user_id"],),
        )
        connection.execute(
            "DELETE FROM login_throttle WHERE client_hash = ?", (client_hash,)
        )
        principal = Principal(row["user_id"], row["username"], row["role"])
        append_event(
            "auth.login_succeeded",
            actor_id=principal.user_id,
            connection=connection,
        )
        return principal


def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    """Resolve and validate a bearer token against the current account state."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[7:]
    try:
        claims = jwt.decode(token, signing_key(), algorithms=["HS256"])
        user_id = claims["sub"]
    except (jwt.PyJWTError, KeyError, TypeError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    with connect() as connection:
        row = connection.execute(
            "SELECT user_id, username, role FROM users WHERE user_id = ? AND enabled = 1",
            (user_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.principal = row["user_id"]
    return Principal(row["user_id"], row["username"], row["role"])


def require_roles(*roles: Role):
    """Build a dependency requiring one of the specified current account roles."""

    def authorize(
        principal: Annotated[Principal, Depends(get_current_user)],
    ) -> Principal:
        if principal.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return principal

    return authorize
