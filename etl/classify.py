from __future__ import annotations

import sqlite3
from typing import Optional

from .config import ALLOWED_ACTOR_TYPES
from .db import utc_now_iso


def resolve_actor_type(
    raw_actor_type: Optional[str],
    override_actor_type: Optional[str] = None,
) -> tuple[str, str]:
    """Determine effective (actor_type, actor_type_source).

    Policy (Contract 1.1.0): attribution relies strictly on explicit source
    labels or recorded manual overrides. Names/usernames are NEVER inspected.
    """
    if override_actor_type is not None:
        normalized_override = override_actor_type.strip().lower()
        if normalized_override not in ALLOWED_ACTOR_TYPES:
            raise ValueError(f"Invalid override actor_type: {override_actor_type!r}")
        return normalized_override, "manual_override"

    if raw_actor_type is None or not str(raw_actor_type).strip():
        return "unknown", "missing"

    normalized = str(raw_actor_type).strip().lower()
    if normalized not in ALLOWED_ACTOR_TYPES:
        raise ValueError(f"Invalid raw actor_type: {raw_actor_type!r}")
    return normalized, "explicit"


def load_actor_overrides(conn: sqlite3.Connection) -> dict[int, str]:
    rows = conn.execute("SELECT user_id, actor_type FROM actor_overrides").fetchall()
    return {int(row["user_id"]): str(row["actor_type"]) for row in rows}


def set_actor_override(
    conn: sqlite3.Connection,
    user_id: int,
    actor_type: str,
    reason: str,
    updated_by: str = "cli",
) -> None:
    """Persist a manual actor classification override and update users if present."""
    normalized = actor_type.strip().lower()
    if normalized not in ALLOWED_ACTOR_TYPES:
        raise ValueError(f"actor_type must be one of {sorted(ALLOWED_ACTOR_TYPES)}")
    if not reason.strip():
        raise ValueError("reason must not be empty for audit traceability")

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO actor_overrides (user_id, actor_type, reason, updated_by, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            actor_type = excluded.actor_type,
            reason = excluded.reason,
            updated_by = excluded.updated_by,
            updated_at = excluded.updated_at
        """,
        (int(user_id), normalized, reason.strip(), updated_by, now),
    )
    conn.execute(
        """
        UPDATE users
        SET actor_type = ?, actor_type_source = 'manual_override'
        WHERE id = ?
        """,
        (normalized, int(user_id)),
    )


def clear_actor_override(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM actor_overrides WHERE user_id = ?", (int(user_id),))
    row = conn.execute(
        "SELECT raw_actor_type FROM users WHERE id = ?", (int(user_id),)
    ).fetchone()
    if row is not None:
        eff, src = resolve_actor_type(row["raw_actor_type"], None)
        conn.execute(
            "UPDATE users SET actor_type = ?, actor_type_source = ? WHERE id = ?",
            (eff, src, int(user_id)),
        )


def list_actor_overrides(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT user_id, actor_type, reason, updated_by, updated_at "
        "FROM actor_overrides ORDER BY user_id"
    ).fetchall()
    return [dict(row) for row in rows]
