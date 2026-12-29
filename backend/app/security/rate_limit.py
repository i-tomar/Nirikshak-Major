"""SQLite-backed fixed-window limits for authenticated heavy operations."""

import math
import time
from hashlib import sha256

from app.security.auth import Principal
from app.security.storage import connect
from fastapi import HTTPException


def consume_rate_limit(
    action: str,
    principal: Principal,
    client_ip: str | None,
    *,
    limit: int,
    window_seconds: int,
) -> None:
    """Consume one per-user/source request slot or reject with Retry-After."""
    identity = "\0".join((action, principal.user_id, client_ip or "unknown"))
    rate_key = sha256(identity.encode("utf-8")).hexdigest()
    now = time.time()
    with connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM endpoint_throttle WHERE window_started < ?",
            (now - max(window_seconds, 3600),),
        )
        row = connection.execute(
            "SELECT window_started, request_count FROM endpoint_throttle "
            "WHERE rate_key = ?",
            (rate_key,),
        ).fetchone()
        if row is None or now - row["window_started"] >= window_seconds:
            connection.execute(
                "INSERT INTO endpoint_throttle (rate_key, window_started, request_count) "
                "VALUES (?, ?, 1) ON CONFLICT(rate_key) DO UPDATE SET "
                "window_started = excluded.window_started, request_count = 1",
                (rate_key, now),
            )
            return
        if row["request_count"] >= limit:
            retry_after = max(
                1, math.ceil(window_seconds - (now - row["window_started"]))
            )
            raise HTTPException(
                status_code=429,
                detail="Request temporarily rate limited",
                headers={"Retry-After": str(retry_after)},
            )
        connection.execute(
            "UPDATE endpoint_throttle SET request_count = request_count + 1 "
            "WHERE rate_key = ?",
            (rate_key,),
        )
