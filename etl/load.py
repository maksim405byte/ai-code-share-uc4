"""Идемпотентная загрузка JSON в SQLite.

Запуск:
    python -m etl.load                 # upsert по ключам
    python -m etl.load --reload        # полная перезагрузка фактов

Всё пишется в одной транзакции. Если проверки качества не пройдены, БД не меняется.
Ручная переклассификация и её журнал переживают и повторную загрузку, и --reload.
"""

import argparse
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from etl import db, dq_checks
from etl.classify import classify, log_change
from etl.config import CONTRACT_VERSION, DEFAULT_DB, DEFAULT_DQ_REPORT, DEFAULT_SOURCE
from etl.models import Dataset

TABLES = ("actors", "projects", "releases", "merge_requests", "mr_changes")


class DataQualityError(Exception):
    def __init__(self, report: dict) -> None:
        super().__init__(dq_checks.format_failures(report))
        self.report = report


def _upsert(conn: sqlite3.Connection, table: str, keys: tuple[str, ...], row: dict) -> int:
    """Вставить или обновить строку. Вернуть 0, если в БД уже ровно такая."""
    columns = list(row)
    values = [c for c in columns if c not in keys]
    sql = (
        f"INSERT INTO {table} ({', '.join(columns)}) "
        f"VALUES ({', '.join(':' + c for c in columns)}) "
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET "
        f"{', '.join(f'{c} = excluded.{c}' for c in values)} "
        f"WHERE {' OR '.join(f'{table}.{c} IS NOT excluded.{c}' for c in values)}"
    )
    return conn.execute(sql, row).rowcount


def _source_value(raw: Any) -> str | None:
    return raw if raw is None or isinstance(raw, str) else repr(raw)


def _load_actors(conn: sqlite3.Connection, data: Dataset, sha: str) -> int:
    changed = 0
    for user in data.users:
        actor_type, basis = classify(user.actor_type)
        is_manual = 0
        current = conn.execute("SELECT * FROM actors WHERE actor_id = ?", (user.id,)).fetchone()
        if current is not None:
            if current["is_manual"]:
                # ручное решение важнее маркировки источника
                actor_type = current["actor_type"]
                basis = current["classification_basis"]
                is_manual = 1
            elif current["actor_type"] != actor_type:
                log_change(
                    conn,
                    user.id,
                    current["actor_type"],
                    actor_type,
                    f"Изменилась маркировка в источнике (sha256 {sha[:12]})",
                )
        changed += _upsert(
            conn,
            "actors",
            ("actor_id",),
            {
                "actor_id": user.id,
                "username": user.username,
                "name": user.name,
                "actor_type": actor_type,
                "role": user.role,
                "classification_basis": basis,
                "source_actor_type": _source_value(user.actor_type),
                "is_manual": is_manual,
            },
        )
    return changed


def _load_projects(conn: sqlite3.Connection, data: Dataset) -> int:
    return sum(
        _upsert(
            conn,
            "projects",
            ("project_id",),
            {
                "project_id": p.id,
                "path": p.path,
                "path_with_namespace": p.path_with_namespace,
                "group_path": p.group_path,
                "parent_id": p.parent_id,
            },
        )
        for p in data.projects
    )


def _load_releases(conn: sqlite3.Connection, data: Dataset) -> int:
    return sum(
        _upsert(
            conn,
            "releases",
            ("tag",),
            {
                "tag": r.tag,
                "release_id": r.id,
                "project_id": r.project_id,
                "released_at": db.utc_iso(r.released_at),
            },
        )
        for r in data.releases
    )


def _load_merge_requests(conn: sqlite3.Connection, data: Dataset) -> int:
    # Загружаются все MR: статус, релиз и тип автора фильтрует расчётное ядро.
    return sum(
        _upsert(
            conn,
            "merge_requests",
            ("project_id", "iid"),
            {
                "mr_id": m.id,
                "project_id": m.project_id,
                "iid": m.iid,
                "author_id": m.author.id,
                "title": m.title,
                "state": m.state,
                "target_branch": m.target_branch,
                "created_at": db.utc_iso(m.created_at),
                "updated_at": db.utc_iso(m.updated_at),
                "merged_at": db.utc_iso(m.merged_at) if m.merged_at else None,
                "closed_at": db.utc_iso(m.closed_at) if m.closed_at else None,
                "release_tag": m.release_tag,
            },
        )
        for m in data.merge_requests
    )


def _load_changes(conn: sqlite3.Connection, data: Dataset) -> int:
    diffs = defaultdict(list)
    for diff in data.diffs:
        diffs[diff.mr_iid].append(diff)

    changed = 0
    for mr in data.merge_requests:
        stored = {
            row["file_path"]
            for row in conn.execute("SELECT file_path FROM mr_changes WHERE mr_id = ?", (mr.id,))
        }
        for diff in diffs[mr.iid]:
            changed += _upsert(
                conn,
                "mr_changes",
                ("mr_id", "file_path"),
                {
                    "mr_id": mr.id,
                    "file_path": diff.file_path,
                    "file_ext": PurePosixPath(diff.file_path).suffix.lstrip(".").lower(),
                    "added_lines": diff.added_lines,
                    "removed_lines": diff.removed_lines,
                },
            )
        # файл пропал из diff этого MR в новом срезе
        for path in stored - {d.file_path for d in diffs[mr.iid]}:
            changed += conn.execute(
                "DELETE FROM mr_changes WHERE mr_id = ? AND file_path = ?", (mr.id, path)
            ).rowcount
    return changed


def _delete_for_reload(conn: sqlite3.Connection, data: Dataset) -> int:
    deleted = 0
    for table in ("mr_changes", "merge_requests", "releases", "projects"):
        deleted += conn.execute(f"DELETE FROM {table}").rowcount
    in_source = {u.id for u in data.users}
    for row in conn.execute("SELECT actor_id FROM actors WHERE is_manual = 0").fetchall():
        if row["actor_id"] not in in_source:
            deleted += conn.execute(
                "DELETE FROM actors WHERE actor_id = ?", (row["actor_id"],)
            ).rowcount
    return deleted


def _stale_warnings(conn: sqlite3.Connection, data: Dataset) -> list[str]:
    """Записи, которые есть в БД, но отсутствуют в загруженном файле."""
    expected = {
        "actors": ("actor_id", {u.id for u in data.users}),
        "projects": ("project_id", {p.id for p in data.projects}),
        "releases": ("tag", {r.tag for r in data.releases}),
        "merge_requests": ("mr_id", {m.id for m in data.merge_requests}),
    }
    warnings = []
    for table, (column, keys) in expected.items():
        stored = {row[0] for row in conn.execute(f"SELECT {column} FROM {table}")}
        if stale := stored - keys:
            warnings.append(
                f"{table}: {len(stale)} записей нет в источнике (для очистки запустите --reload)"
            )
    return warnings


def _write_meta(conn: sqlite3.Connection, report: dict, data_changed: bool) -> None:
    meta = {
        "source_file": report["source_file"],
        "source_sha256": report["source_sha256"],
        "contract_version": CONTRACT_VERSION,
        "dq_status": report["status"],
        "dq_error_count": str(report["error_count"]),
    }
    stored = db.read_meta(conn)
    # loaded_at меняется только вместе с данными: повторный запуск не трогает БД
    if data_changed or any(stored.get(key) != value for key, value in meta.items()):
        meta["loaded_at"] = db.utc_now()
        for key, value in meta.items():
            _upsert(conn, "meta", ("key",), {"key": key, "value": value})


def load(
    source: str | Path = DEFAULT_SOURCE,
    db_path: str | Path = DEFAULT_DB,
    report_path: str | Path | None = DEFAULT_DQ_REPORT,
    reload: bool = False,
) -> dict:
    """Проверить файл и загрузить его в БД. Вернуть сводку."""
    source = Path(source)
    data, report = dq_checks.check_source(source.read_bytes(), source.name)
    if report_path is not None:
        dq_checks.write_report(report, report_path)
    if data is None or report["status"] != "passed":
        raise DataQualityError(report)

    conn = db.connect(db_path)
    try:
        db.apply_schema(conn)
        with db.transaction(conn):
            changed = _delete_for_reload(conn, data) if reload else 0
            changed += _load_actors(conn, data, report["source_sha256"])
            changed += _load_projects(conn, data)
            changed += _load_releases(conn, data)
            changed += _load_merge_requests(conn, data)
            changed += _load_changes(conn, data)
            _write_meta(conn, report, data_changed=changed > 0)
            warnings = _stale_warnings(conn, data)
        rows = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        conn.close()

    return {
        "db_path": str(db_path),
        "source_sha256": report["source_sha256"],
        "changed_rows": changed,
        "rows": rows,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Загрузка данных UC-4 в SQLite")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=DEFAULT_DQ_REPORT)
    parser.add_argument("--reload", action="store_true", help="полная перезагрузка фактов")
    args = parser.parse_args(argv)

    if not args.source.is_file():
        print(f"Нет файла с данными: {args.source}", file=sys.stderr)
        return 2

    try:
        summary = load(args.source, args.db, args.report, args.reload)
    except DataQualityError as error:
        print(error, file=sys.stderr)
        print("База данных не изменена.", file=sys.stderr)
        return 1
    except sqlite3.IntegrityError as error:
        print(f"Файл конфликтует с данными в БД: {error}", file=sys.stderr)
        print("База данных не изменена. Попробуйте запустить с --reload.", file=sys.stderr)
        return 1

    print(f"БД: {summary['db_path']}")
    print(f"SHA-256 источника: {summary['source_sha256']}")
    print("Строк: " + ", ".join(f"{k}={v}" for k, v in summary["rows"].items()))
    print(f"Изменено строк: {summary['changed_rows']}")
    for warning in summary["warnings"]:
        print(f"ВНИМАНИЕ: {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
