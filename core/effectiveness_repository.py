"""Read-only adapter for the proposed FR-4 SQLite facts in U1's PR #10."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    PipelineResult,
)
from .models import MRKey

_MISSING_AUTHOR_BASIS = "default:missing_author"


@dataclass(frozen=True)
class EffectivenessSnapshot:
    mrs: tuple[EffectivenessMR, ...]
    discussions: tuple[DiscussionThread, ...]
    pipelines: tuple[PipelineResult, ...]


class SQLiteEffectivenessRepository:
    """Read the three FR-4 inputs in one snapshot, independent of the ETL package."""

    def __init__(self, path: str | Path) -> None:
        self._uri = Path(path).expanduser().resolve().as_uri() + "?mode=ro"

    def read_snapshot(self) -> EffectivenessSnapshot:
        with closing(sqlite3.connect(self._uri, uri=True)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            try:
                # Both FR-4 schema revisions report contract version 1.1.0.
                actor_columns = {row["name"] for row in conn.execute("PRAGMA table_info(actors)")}
                actor_query = "SELECT actor_id FROM actors WHERE classification_basis IS NOT ?"
                if "in_source" in actor_columns:
                    actor_query += " AND in_source = 1"
                known_actors = {actor_id for (actor_id,) in conn.execute(actor_query, (_MISSING_AUTHOR_BASIS,))}
                mrs = _read_mrs(conn, known_actors)
                keys = {mr_id: mr.key for mr_id, mr in mrs.items()}
                discussions = _read_discussions(conn, keys, known_actors)
                pipelines = _read_pipelines(conn, keys)
                # The fact views use inner joins and can hide broken foreign keys in a damaged DB.
                orphan = conn.execute("""
                    SELECT "table", rowid, parent FROM pragma_foreign_key_check
                    WHERE "table" IN ('merge_requests', 'discussions', 'discussion_notes', 'pipeline_results')
                    LIMIT 1
                """).fetchone()
                if orphan is not None:
                    raise ValueError(f"Orphan FR-4 row in {orphan[0]} (rowid {orphan[1]}), expected {orphan[2]}")
            except sqlite3.OperationalError as exc:
                if str(exc).startswith(("no such table:", "no such column:")):
                    raise ValueError(f"SQLite FR-4 contract is unavailable: {exc}") from exc
                raise

        return EffectivenessSnapshot(tuple(mrs.values()), discussions, pipelines)


def _read_mrs(conn: sqlite3.Connection, known_actors: set[int]) -> dict[int, EffectivenessMR]:
    mrs: dict[int, EffectivenessMR] = {}
    seen_keys: set[MRKey] = set()
    for row in conn.execute("""
        SELECT mr_id, project_id, mr_iid, state, created_at, author_id, actor_type, role, release_tag
        FROM v_mr_facts ORDER BY project_id, mr_iid
    """):
        mr_id, author_id = row["mr_id"], row["author_id"]
        try:
            created_at = datetime.fromisoformat(row["created_at"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid FR-4 created_at for MR {mr_id}: {row['created_at']!r}") from exc
        mr = EffectivenessMR(
            project_id=row["project_id"], iid=row["mr_iid"], state=row["state"], created_at=created_at,
            author_id=author_id if author_id in known_actors else None,
            actor_type=row["actor_type"], role=row["role"], release_tag=row["release_tag"],
        )
        if mr.key in seen_keys:
            raise ValueError(f"Duplicate MR key in v_mr_facts: {mr.key!r}")
        if mr_id in mrs:
            raise ValueError(f"Duplicate mr_id in v_mr_facts: {mr_id!r}")
        mrs[mr_id] = mr
        seen_keys.add(mr.key)
    return mrs


def _mr_key(row: sqlite3.Row, keys: dict[int, MRKey], source: str) -> MRKey:
    key = row["project_id"], row["mr_iid"]
    if keys.get(row["mr_id"]) != key:
        raise ValueError(f"{source} references unknown MR or mismatched key: {row['mr_id']!r}, {key!r}")
    return key


def _read_discussions(
    conn: sqlite3.Connection, keys: dict[int, MRKey], known_actors: set[int],
) -> tuple[DiscussionThread, ...]:
    threads: dict[str, sqlite3.Row] = {}
    for row in conn.execute("""
        SELECT discussion_id, mr_id, project_id, mr_iid, individual_note, notes_count
        FROM v_thread_facts ORDER BY project_id, mr_iid, discussion_id
    """):
        discussion_id = row["discussion_id"]
        if discussion_id in threads:
            raise ValueError(f"Duplicate discussion ID in v_thread_facts: {discussion_id!r}")
        _mr_key(row, keys, "Discussion")
        threads[discussion_id] = row

    notes_by_thread: defaultdict[str, list[DiscussionNote]] = defaultdict(list)
    note_ids: set[int] = set()
    for row in conn.execute("""
        SELECT note_id, discussion_id, mr_id, is_system, resolvable, resolved, resolved_by_id
        FROM discussion_notes ORDER BY discussion_id, note_id
    """):
        note_id, discussion_id = row["note_id"], row["discussion_id"]
        if note_id in note_ids:
            raise ValueError(f"Duplicate note ID in discussion_notes: {note_id!r}")
        thread = threads.get(discussion_id)
        if thread is None:
            raise ValueError(f"Note {note_id!r} references unknown discussion {discussion_id!r}")
        if row["mr_id"] != thread["mr_id"]:
            raise ValueError(f"Note {note_id!r} has a different MR than discussion {discussion_id!r}")
        resolved_by = row["resolved_by_id"]
        notes_by_thread[discussion_id].append(DiscussionNote(
            system=bool(row["is_system"]), resolvable=bool(row["resolvable"]), resolved=bool(row["resolved"]),
            resolved_by=resolved_by if resolved_by in known_actors else None,
            note_id=note_id,
        ))
        note_ids.add(note_id)

    result = []
    for discussion_id, row in threads.items():
        notes = tuple(notes_by_thread.get(discussion_id, ()))
        if len(notes) != row["notes_count"]:
            raise ValueError(f"Unexpected notes_count for discussion {discussion_id!r}")
        result.append(DiscussionThread(
            keys[row["mr_id"]], discussion_id, notes, individual_note=bool(row["individual_note"]),
        ))
    return tuple(result)


def _read_pipelines(conn: sqlite3.Connection, keys: dict[int, MRKey]) -> tuple[PipelineResult, ...]:
    results = []
    seen: set[MRKey] = set()
    # The view already selects the last run by run_seq and includes MRs without a run.
    for row in conn.execute("""
        SELECT mr_id, project_id, mr_iid, has_pipeline, run_seq, lint_status, test_status, sast_status
        FROM v_pipeline_facts ORDER BY project_id, mr_iid
    """):
        key = _mr_key(row, keys, "Pipeline")
        if key in seen:
            raise ValueError(f"Duplicate pipeline result in v_pipeline_facts for MR {key!r}")
        seen.add(key)
        if row["has_pipeline"]:
            run_seq = row["run_seq"]
            if type(run_seq) is not int or run_seq < 1:
                raise ValueError(f"Invalid run_seq in v_pipeline_facts for MR {key!r}: {run_seq!r}")
            results.append(PipelineResult(
                key, row["lint_status"], row["test_status"], row["sast_status"], run_seq=run_seq,
            ))
    missing = set(keys.values()) - seen
    if missing:
        raise ValueError(f"v_pipeline_facts is missing a row for MR {min(missing)!r}")
    return tuple(results)
