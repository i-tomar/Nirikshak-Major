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
        path.chmod(0o600)
    except OSError:
        pass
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
                    CREATE TABLE IF NOT EXISTS cases (
                        case_id TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL REFERENCES users(user_id),
                        title TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        snapshot_json TEXT NOT NULL,
                        snapshot_sha256 TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        deleted_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS case_assignments (
                        case_id TEXT NOT NULL REFERENCES cases(case_id),
                        user_id TEXT NOT NULL REFERENCES users(user_id),
                        assigned_at TEXT NOT NULL,
                        PRIMARY KEY (case_id, user_id)
                    );
                    CREATE TABLE IF NOT EXISTS case_leads (
                        lead_id TEXT PRIMARY KEY,
                        case_id TEXT NOT NULL REFERENCES cases(case_id),
                        alert_id TEXT NOT NULL,
                        wallet_address TEXT NOT NULL,
                        snapshot_json TEXT NOT NULL,
                        snapshot_sha256 TEXT NOT NULL,
                        added_by TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (case_id, alert_id)
                    );
                    CREATE TABLE IF NOT EXISTS case_notes (
                        note_id TEXT PRIMARY KEY,
                        case_id TEXT NOT NULL REFERENCES cases(case_id),
                        author_id TEXT NOT NULL,
                        body TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS case_decisions (
                        decision_id TEXT PRIMARY KEY,
                        case_id TEXT NOT NULL REFERENCES cases(case_id),
                        lead_id TEXT REFERENCES case_leads(lead_id),
                        actor_id TEXT NOT NULL,
                        decision TEXT NOT NULL CHECK (
                            decision IN ('confirm', 'reject', 'annotate')
                        ),
                        body TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS case_exports (
                        export_id TEXT PRIMARY KEY,
                        case_id TEXT NOT NULL REFERENCES cases(case_id),
                        snapshot_sha256 TEXT NOT NULL,
                        pdf_sha256 TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS cases_visible_by_owner
                    ON cases(owner_id, deleted_at, updated_at);
                    CREATE INDEX IF NOT EXISTS case_notes_by_case
                    ON case_notes(case_id, created_at);
                    CREATE INDEX IF NOT EXISTS case_decisions_by_case
                    ON case_decisions(case_id, created_at);
                    CREATE INDEX IF NOT EXISTS case_exports_by_case
                    ON case_exports(case_id, created_at);
                    CREATE TRIGGER IF NOT EXISTS case_exports_no_update
                    BEFORE UPDATE ON case_exports BEGIN
                        SELECT RAISE(ABORT, 'case export records are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_exports_no_delete
                    BEFORE DELETE ON case_exports BEGIN
                        SELECT RAISE(ABORT, 'case export records are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS cases_snapshot_immutable
                    BEFORE UPDATE OF snapshot_json, snapshot_sha256 ON cases BEGIN
                        SELECT RAISE(ABORT, 'case provenance snapshots are immutable');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_leads_no_update
                    BEFORE UPDATE ON case_leads BEGIN
                        SELECT RAISE(ABORT, 'pinned lead snapshots are immutable');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_leads_no_delete
                    BEFORE DELETE ON case_leads BEGIN
                        SELECT RAISE(ABORT, 'pinned lead snapshots are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_notes_no_update
                    BEFORE UPDATE ON case_notes BEGIN
                        SELECT RAISE(ABORT, 'case notes are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_notes_no_delete
                    BEFORE DELETE ON case_notes BEGIN
                        SELECT RAISE(ABORT, 'case notes are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_decisions_no_update
                    BEFORE UPDATE ON case_decisions BEGIN
                        SELECT RAISE(ABORT, 'case decisions are append-only');
                    END;
                    CREATE TRIGGER IF NOT EXISTS case_decisions_no_delete
                    BEFORE DELETE ON case_decisions BEGIN
                        SELECT RAISE(ABORT, 'case decisions are append-only');
                    END;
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
