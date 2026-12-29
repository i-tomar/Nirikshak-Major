"""Append-only SHA-256 chained security event ledger."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.security.storage import connect

GENESIS_HASH = "0" * 64


def _event_hash(
    occurred_at: str,
    actor_id: str | None,
    action: str,
    target_ref: str | None,
    previous_hash: str,
) -> str:
    canonical = json.dumps(
        {
            "action": action,
            "actor_id": actor_id,
            "occurred_at": occurred_at,
            "previous_hash": previous_hash,
            "target_ref": target_ref,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def append_event(
    action: str,
    *,
    actor_id: str | None = None,
    target_ref: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> None:
    """Append metadata only; never record credentials, tokens, or request payloads."""
    if connection is None:
        with connect() as owned_connection:
            append_event(
                action,
                actor_id=actor_id,
                target_ref=target_ref,
                connection=owned_connection,
            )
        return
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    last = connection.execute(
        "SELECT event_hash FROM audit_events ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous_hash = last["event_hash"] if last else GENESIS_HASH
    occurred_at = datetime.now(UTC).isoformat()
    digest = _event_hash(occurred_at, actor_id, action, target_ref, previous_hash)
    connection.execute(
        "INSERT INTO audit_events "
        "(occurred_at, actor_id, action, target_ref, previous_hash, event_hash) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (occurred_at, actor_id, action, target_ref, previous_hash, digest),
    )


def verify_chain() -> dict[str, Any]:
    """Verify every row in sequence and return a bounded summary."""
    with connect() as connection:
        rows = connection.execute(
            "SELECT sequence, occurred_at, actor_id, action, target_ref, "
            "previous_hash, event_hash FROM audit_events ORDER BY sequence"
        ).fetchall()
    expected_previous = GENESIS_HASH
    checked_events = 0
    for row in rows:
        expected = _event_hash(
            row["occurred_at"],
            row["actor_id"],
            row["action"],
            row["target_ref"],
            expected_previous,
        )
        if row["previous_hash"] != expected_previous or row["event_hash"] != expected:
            return {"valid": False, "checked_events": checked_events}
        expected_previous = row["event_hash"]
        checked_events += 1
    return {"valid": True, "checked_events": checked_events}


def list_events(limit: int) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT sequence, occurred_at, actor_id, action, target_ref, event_hash "
            "FROM audit_events ORDER BY sequence DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
