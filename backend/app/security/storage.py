"""Persistent SQLite storage for local identities and security events."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

_SCHEMA_LOCK = Lock()
_INITIALIZED_DATABASES: set[Path] = set()


def security_directory() -> Path:
    """Return the configured runtime directory, outside the source tree by default."""
    configured = os.environ.get("NIRIKSHAK_SECURITY_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".nirikshak" / "security"


def database_path() -> Path:
    return security_directory() / "security.sqlite3"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    directory = security_directory()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        directory.chmod(0o700)
    except OSError:
        pass
    path = database_path().resolve()
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        with _SCHEMA_LOCK:
            if path not in _INITIALIZED_DATABASES:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        user_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL CHECK (role IN ('admin', 'analyst', 'viewer')),
                        enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        locked_until REAL
                    );
                    CREATE TABLE IF NOT EXISTS login_throttle (
                        client_hash TEXT PRIMARY KEY,
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        locked_until REAL,
                        updated_at REAL NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS endpoint_throttle (
                        rate_key TEXT PRIMARY KEY,
                        window_started REAL NOT NULL,
                        request_count INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS audit_events (
                        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                        occurred_at TEXT NOT NULL,
                        actor_id TEXT,
                        action TEXT NOT NULL,
                        target_ref TEXT,
                        previous_hash TEXT NOT NULL,
                        event_hash TEXT NOT NULL
                    );
                    CREATE TRIGGER IF NOT EXISTS audit_events_no_update
                    BEFORE UPDATE ON audit_events BEGIN
                        SELECT RAISE(ABORT, 'audit events are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
                    BEFORE DELETE ON audit_events BEGIN
                        SELECT RAISE(ABORT, 'audit events are append-only');
                    END;
                    """
                )
                throttle_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(login_throttle)")
                }
                if "updated_at" not in throttle_columns:
                    connection.execute(
                        "ALTER TABLE login_throttle ADD COLUMN "
                        "updated_at REAL NOT NULL DEFAULT 0"
                    )
                _INITIALIZED_DATABASES.add(path)
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
