"""Read-only input snapshots from the SQLite data contract of UC-4."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .models import NormalizedFileChange, NormalizedMR, NormalizedRelease, ReportContext


@dataclass(frozen=True)
class RepositorySnapshot:
    mrs: tuple[NormalizedMR, ...]
    file_changes: tuple[NormalizedFileChange, ...]
    releases: tuple[NormalizedRelease, ...]
    context: ReportContext | None


class SQLiteRepository:
    """Read the input from an existing database without depending on the ETL package."""

    def __init__(self, path: str | Path) -> None:
        self._uri = Path(path).expanduser().resolve().as_uri() + "?mode=ro"

    def read_snapshot(self, *, calculated_at: datetime | None = None) -> RepositorySnapshot:
        """Read all inputs in one transaction. Supply a time to include ReportContext."""
        with closing(sqlite3.connect(self._uri, uri=True)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")

            mrs = []
            for row in conn.execute(
                """SELECT project_id, mr_iid AS iid, mr_id, state, added_lines, removed_lines,
                          actor_type, release_tag, group_path, author_id, role, merged_at, title, author_name
                   FROM v_mr_lines
                   ORDER BY project_id, mr_iid"""
            ):
                fields = dict(row)
                if fields["merged_at"] is not None:
                    fields["merged_at"] = datetime.fromisoformat(fields["merged_at"])
                mrs.append(NormalizedMR(**fields))

            file_changes = tuple(
                NormalizedFileChange(**dict(row))
                for row in conn.execute(
                    """SELECT project_id, mr_iid AS iid, file_path, added_lines, removed_lines
                       FROM v_file_changes
                       ORDER BY project_id, mr_iid, file_path"""
                )
            )
            releases = tuple(
                NormalizedRelease(tag, datetime.fromisoformat(released_at))
                for tag, released_at in conn.execute(
                    "SELECT tag, released_at FROM releases ORDER BY released_at, tag"
                )
            )

            context = None
            if calculated_at is not None:
                meta = dict(conn.execute(
                    "SELECT key, value FROM meta WHERE key IN ('contract_version', 'source_sha256')"
                ))
                missing = {"contract_version", "source_sha256"} - meta.keys()
                if missing:
                    raise ValueError(f"SQLite meta is missing: {', '.join(sorted(missing))}")
                context = ReportContext(
                    contract_version=meta["contract_version"],
                    dataset_sha256=meta["source_sha256"],
                    calculated_at=calculated_at,
                )

        return RepositorySnapshot(tuple(mrs), file_changes, releases, context)
