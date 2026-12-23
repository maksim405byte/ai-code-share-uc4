from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import CONTRACT_VERSION, SCHEMA_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def apply_schema(conn: sqlite3.Connection, schema_path: Path = SCHEMA_PATH) -> None:
    sql = schema_path.read_text(encoding="utf-8")
    conn.executescript(sql)
    conn.execute("PRAGMA foreign_keys = ON;")


def reset_data_tables(conn: sqlite3.Connection) -> None:
    """Clear snapshot data tables while preserving manual actor_overrides and audit history."""
    conn.execute("PRAGMA foreign_keys = ON;")
    tables_in_order = (
        "discussion_notes",
        "discussions",
        "pipeline_results",
        "diffs",
        "merge_requests",
        "releases",
        "projects",
        "users",
    )
    for table in tables_in_order:
        conn.execute(f"DELETE FROM {table}")


def set_schema_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO schema_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
        """,
        (key, value, utc_now_iso()),
    )


def get_contract_version(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key = 'contract_version'"
    ).fetchone()
    return row["value"] if row else CONTRACT_VERSION
