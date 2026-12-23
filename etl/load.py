from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .classify import load_actor_overrides, resolve_actor_type
from .config import CONTRACT_VERSION, DEFAULT_DB_PATH, DEFAULT_INPUT_PATH
from .db import apply_schema, connect, reset_data_tables, set_schema_meta, utc_now_iso
from .dq_checks import DQReport, _format_report, load_dataset_json, run_dq_checks
from .models import DatasetPayload


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _prune_missing(conn: sqlite3.Connection, table: str, pk_col: str, keep_ids: set[Any]) -> None:
    if not keep_ids:
        conn.execute(f"DELETE FROM {table}")
        return
    existing = {row[0] for row in conn.execute(f"SELECT {pk_col} FROM {table}").fetchall()}
    stale = existing - keep_ids
    if stale:
        conn.executemany(f"DELETE FROM {table} WHERE {pk_col} = ?", [(x,) for x in stale])


def _recompute_latest_pipelines(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE pipeline_results SET is_latest = 0")
    conn.execute(
        """
        WITH ranked AS (
            SELECT
                id,
                ROW_NUMBER() OVER (
                    PARTITION BY mr_id
                    ORDER BY COALESCE(finished_at, created_at, '') DESC, id DESC
                ) AS rn
            FROM pipeline_results
        )
        UPDATE pipeline_results
        SET is_latest = 1
        WHERE id IN (SELECT id FROM ranked WHERE rn = 1)
        """
    )


def load_dataset_into_db(
    dataset: DatasetPayload,
    db_path: Path,
    source_file: str = "<memory>",
    source_sha256: str = "",
    reload_all: bool = False,
    dry_run: bool = False,
) -> tuple[DQReport, dict[str, int]]:
    """Validate, run DQ checks, and idempotently load DatasetPayload into SQLite."""
    report = run_dq_checks(dataset, source_file=source_file)
    if report.has_blocking_errors or dry_run:
        return report, {}

    conn = connect(db_path)
    try:
        apply_schema(conn)
        conn.execute("BEGIN")
        try:
            # Preserve manual overrides across both incremental runs and --reload.
            overrides = load_actor_overrides(conn)

            if reload_all:
                reset_data_tables(conn)

            # 1. Projects
            project_ids: set[int] = set()
            for proj in dataset.projects:
                project_ids.add(proj.id)
                conn.execute(
                    """
                    INSERT INTO projects (id, path, name)
                    VALUES (?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        path = excluded.path,
                        name = excluded.name
                    """,
                    (proj.id, proj.resolved_path(), proj.name),
                )

            # 2. Releases (register explicit releases + any tags referenced by MRs)
            release_tags: set[str] = set()
            for rel in dataset.releases:
                release_tags.add(rel.tag)
                conn.execute(
                    """
                    INSERT INTO releases (tag, id, released_at, description)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(tag) DO UPDATE SET
                        id = excluded.id,
                        released_at = excluded.released_at,
                        description = excluded.description
                    """,
                    (rel.tag, rel.id, rel.released_at, rel.description),
                )
            for mr in dataset.merge_requests:
                if mr.release_tag and mr.release_tag not in release_tags:
                    release_tags.add(mr.release_tag)
                    conn.execute(
                        "INSERT OR IGNORE INTO releases (tag, id, released_at, description) VALUES (?, NULL, NULL, NULL)",
                        (mr.release_tag,),
                    )

            # 3. Users (apply overrides without overwriting actor_overrides)
            user_ids: set[int] = set()
            for user in dataset.users:
                user_ids.add(user.id)
                eff_type, eff_source = resolve_actor_type(
                    user.actor_type, overrides.get(user.id)
                )
                conn.execute(
                    """
                    INSERT INTO users (id, username, name, raw_actor_type, actor_type, actor_type_source, role)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        username = excluded.username,
                        name = excluded.name,
                        raw_actor_type = excluded.raw_actor_type,
                        actor_type = excluded.actor_type,
                        actor_type_source = excluded.actor_type_source,
                        role = excluded.role
                    """,
                    (
                        user.id,
                        user.username,
                        user.name,
                        user.actor_type,
                        eff_type,
                        eff_source,
                        user.role,
                    ),
                )

            # 4. Merge requests
            mr_ids: set[int] = set()
            for mr in dataset.merge_requests:
                mr_ids.add(mr.id)
                conn.execute(
                    """
                    INSERT INTO merge_requests (
                        id, iid, project_id, author_id, title, state, release_tag,
                        created_at, updated_at, merged_at, closed_at,
                        target_branch, source_branch, web_url, is_draft
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        iid = excluded.iid,
                        project_id = excluded.project_id,
                        author_id = excluded.author_id,
                        title = excluded.title,
                        state = excluded.state,
                        release_tag = excluded.release_tag,
                        created_at = excluded.created_at,
                        updated_at = excluded.updated_at,
                        merged_at = excluded.merged_at,
                        closed_at = excluded.closed_at,
                        target_branch = excluded.target_branch,
                        source_branch = excluded.source_branch,
                        web_url = excluded.web_url,
                        is_draft = excluded.is_draft
                    """,
                    (
                        mr.id,
                        mr.iid,
                        mr.project_id,
                        mr.author_id,
                        mr.title,
                        mr.state,
                        mr.release_tag,
                        mr.created_at,
                        mr.updated_at,
                        mr.merged_at,
                        mr.closed_at,
                        mr.target_branch,
                        mr.source_branch,
                        mr.web_url,
                        int(mr.is_draft),
                    ),
                )

            # 5. Diffs
            diff_ids: set[str] = set()
            for idx, diff in enumerate(dataset.diffs):
                did = diff.id or f"{diff.mr_id}:{diff.file_path}:{idx}"
                diff_ids.add(did)
                conn.execute(
                    """
                    INSERT INTO diffs (id, mr_id, file_path, additions, deletions, change_type)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        mr_id = excluded.mr_id,
                        file_path = excluded.file_path,
                        additions = excluded.additions,
                        deletions = excluded.deletions,
                        change_type = excluded.change_type
                    """,
                    (did, diff.mr_id, diff.file_path, diff.additions, diff.deletions, diff.change_type),
                )

            # 6. Discussions & notes (optional FR-4 sections)
            notes = dataset.flattened_notes()
            notes_count_by_disc: dict[str, int] = {}
            for note in notes:
                if note.discussion_id:
                    notes_count_by_disc[note.discussion_id] = (
                        notes_count_by_disc.get(note.discussion_id, 0) + 1
                    )

            disc_ids: set[str] = set()
            disc_mr_map: dict[str, int] = {}
            for disc in dataset.discussions or []:
                disc_ids.add(disc.id)
                disc_mr_map[disc.id] = disc.mr_id
                conn.execute(
                    """
                    INSERT INTO discussions (
                        id, mr_id, individual_note, resolvable, resolved,
                        resolved_by_id, resolved_at, created_at, notes_count
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        mr_id = excluded.mr_id,
                        individual_note = excluded.individual_note,
                        resolvable = excluded.resolvable,
                        resolved = excluded.resolved,
                        resolved_by_id = excluded.resolved_by_id,
                        resolved_at = excluded.resolved_at,
                        created_at = excluded.created_at,
                        notes_count = excluded.notes_count
                    """,
                    (
                        disc.id,
                        disc.mr_id,
                        int(disc.individual_note),
                        int(disc.resolvable),
                        int(disc.resolved),
                        disc.resolved_by_id,
                        disc.resolved_at,
                        disc.created_at,
                        notes_count_by_disc.get(disc.id, 0),
                    ),
                )

            note_ids: set[str] = set()
            for note in notes:
                if not note.discussion_id:
                    continue
                note_ids.add(note.id)
                mr_id = note.mr_id if note.mr_id is not None else disc_mr_map[note.discussion_id]
                conn.execute(
                    """
                    INSERT INTO discussion_notes (
                        id, discussion_id, mr_id, author_id, body, system,
                        resolvable, resolved, resolved_by_id, resolved_at,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        discussion_id = excluded.discussion_id,
                        mr_id = excluded.mr_id,
                        author_id = excluded.author_id,
                        body = excluded.body,
                        system = excluded.system,
                        resolvable = excluded.resolvable,
                        resolved = excluded.resolved,
                        resolved_by_id = excluded.resolved_by_id,
                        resolved_at = excluded.resolved_at,
                        created_at = excluded.created_at,
                        updated_at = excluded.updated_at
                    """,
                    (
                        note.id,
                        note.discussion_id,
                        mr_id,
                        note.author_id,
                        note.body,
                        int(note.system),
                        int(note.resolvable),
                        int(note.resolved),
                        note.resolved_by_id,
                        note.resolved_at,
                        note.created_at,
                        note.updated_at,
                    ),
                )

            # 7. Pipeline results (optional FR-4 section; multiple runs per MR supported)
            pipe_ids: set[str] = set()
            for idx, pipe in enumerate(dataset.pipelines or []):
                pid = pipe.id or f"{pipe.mr_id}:run:{idx}"
                pipe_ids.add(pid)
                conn.execute(
                    """
                    INSERT INTO pipeline_results (
                        id, mr_id, pipeline_ref, status, lint_status, tests_status,
                        sast_status, duration_seconds, created_at, finished_at, is_latest
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    ON CONFLICT(id) DO UPDATE SET
                        mr_id = excluded.mr_id,
                        pipeline_ref = excluded.pipeline_ref,
                        status = excluded.status,
                        lint_status = excluded.lint_status,
                        tests_status = excluded.tests_status,
                        sast_status = excluded.sast_status,
                        duration_seconds = excluded.duration_seconds,
                        created_at = excluded.created_at,
                        finished_at = excluded.finished_at
                    """,
                    (
                        pid,
                        pipe.mr_id,
                        pipe.pipeline_ref,
                        pipe.status,
                        pipe.resolved_lint_status(),
                        pipe.resolved_tests_status(),
                        pipe.resolved_sast_status(),
                        pipe.duration_seconds,
                        pipe.created_at,
                        pipe.finished_at,
                    ),
                )

            # 8. Prune records absent from the new snapshot (child -> parent order)
            if not reload_all:
                _prune_missing(conn, "discussion_notes", "id", note_ids)
                _prune_missing(conn, "discussions", "id", disc_ids)
                _prune_missing(conn, "pipeline_results", "id", pipe_ids)
                _prune_missing(conn, "diffs", "id", diff_ids)
                _prune_missing(conn, "merge_requests", "id", mr_ids)
                _prune_missing(conn, "releases", "tag", release_tags)
                _prune_missing(conn, "projects", "id", project_ids)
                _prune_missing(conn, "users", "id", user_ids)

            _recompute_latest_pipelines(conn)

            # 9. Metadata & DQ audit log
            now = utc_now_iso()
            set_schema_meta(conn, "contract_version", CONTRACT_VERSION)
            set_schema_meta(conn, "source_file", source_file)
            set_schema_meta(conn, "source_sha256", source_sha256)
            set_schema_meta(conn, "loaded_at", now)

            conn.execute(
                """
                INSERT INTO dq_reports (run_at, source_file, blocking_count, warning_count, report_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    now,
                    source_file,
                    len(report.errors),
                    len(report.warnings),
                    json.dumps(report.to_dict(), ensure_ascii=False),
                ),
            )

            counts = {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "users",
                    "projects",
                    "releases",
                    "merge_requests",
                    "diffs",
                    "discussions",
                    "discussion_notes",
                    "pipeline_results",
                    "actor_overrides",
                )
            }
            conn.commit()
            return report, counts
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load JSON dataset into SQLite (Contract 1.1.0)")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_PATH, help="Path to source JSON")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to target SQLite DB")
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Full reload of snapshot tables while preserving actor_overrides",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and run DQ checks without writing to SQLite",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Return non-zero exit code if warnings are present",
    )
    args = parser.parse_args(argv)

    if not args.input.exists():
        print(f"ERROR: input file not found: {args.input}", file=sys.stderr)
        return 1

    dataset = load_dataset_json(args.input)
    report, counts = load_dataset_into_db(
        dataset=dataset,
        db_path=args.db,
        source_file=str(args.input),
        source_sha256=_sha256_file(args.input),
        reload_all=args.reload,
        dry_run=args.dry_run,
    )
    print(_format_report(report))
    if report.has_blocking_errors:
        print("ABORTED: blocking DQ errors found, database was not modified.", file=sys.stderr)
        return 1
    if not args.dry_run:
        print(f"Loaded into {args.db} (contract v{CONTRACT_VERSION}): {counts}")
    if args.strict_warnings and report.warnings:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
