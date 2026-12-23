"""Идемпотентная загрузка JSON в SQLite.

Запуск:
    python -m etl.load                 # привести БД к составу файла (upsert по ключам)
    python -m etl.load --reload        # полная перезагрузка фактов

Файл считается полным срезом: чего в нём нет, удаляется из БД, поэтому
meta.source_sha256 всегда описывает фактические данные.

Всё пишется в одной транзакции. Если проверки качества не пройдены, БД не меняется.
Ручная переклассификация и её журнал переживают и повторную загрузку, и --reload.
"""

import argparse
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from etl import db, dq_checks
from etl.classify import classify, log_change
from etl.config import (
    CONTRACT_VERSION,
    DEFAULT_DB,
    DEFAULT_DQ_REPORT,
    DEFAULT_SOURCE,
    UNKNOWN_AUTHOR_ID,
    UNKNOWN_AUTHOR_NAME,
    UNKNOWN_AUTHOR_USERNAME,
)
from etl.models import Dataset, MergeRequest

TABLES = ("actors", "projects", "releases", "merge_requests", "mr_changes")
# FR-4 / UC-3 (контракт 1.1.0). Считаются отдельно, чтобы не менять формат сводки UC-4.
FR4_TABLES = ("discussions", "discussion_notes", "pipeline_results")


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


def _author_id(mr: MergeRequest, known: set[int]) -> int:
    """Автор не указан или не найден в users: MR достаётся служебному актору unknown."""
    return mr.author_id if mr.author_id in known else UNKNOWN_AUTHOR_ID


def _note_author_id(note: Any) -> int:
    """Пустой author у комментария сохраняется как служебный unknown (actor_id = 0)."""
    return note.author.id if note.author.id is not None else UNKNOWN_AUTHOR_ID


def _actor_ids(data: Dataset) -> set[int]:
    """id акторов, которые должны быть в БД после загрузки файла."""
    ids = {u.id for u in data.users}
    needs_unknown = any(_author_id(m, ids) == UNKNOWN_AUTHOR_ID for m in data.merge_requests)
    needs_unknown = needs_unknown or any(
        _note_author_id(note) == UNKNOWN_AUTHOR_ID
        for discussion in data.discussions
        for note in discussion.notes
    )
    if needs_unknown:
        ids.add(UNKNOWN_AUTHOR_ID)
    return ids


def _source_value(raw: Any) -> str | None:
    return raw if raw is None or isinstance(raw, str) else repr(raw)


def _load_actors(conn: sqlite3.Connection, data: Dataset, sha: str) -> int:
    changed = 0
    for user in data.users:
        actor_type, basis = classify(user.actor_type)
        is_manual = 0
        current = conn.execute("SELECT * FROM actors WHERE actor_id = ?", (user.id,)).fetchone()
        if current is not None:
            if current["is_manual"] and current["username"] == user.username:
                # ручное решение важнее маркировки источника
                actor_type = current["actor_type"]
                basis = current["classification_basis"]
                is_manual = 1
            elif current["is_manual"]:
                # id занят другим пользователем: чужое ручное решение не переносим
                log_change(
                    conn,
                    user.id,
                    current["actor_type"],
                    actor_type,
                    f"Идентичность actor_id изменилась: {current['username']!r}"
                    f" -> {user.username!r} (sha256 {sha[:12]})",
                )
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
                "in_source": 1,
            },
        )
    if UNKNOWN_AUTHOR_ID in _actor_ids(data):
        changed += _upsert(
            conn,
            "actors",
            ("actor_id",),
            {
                "actor_id": UNKNOWN_AUTHOR_ID,
                "username": UNKNOWN_AUTHOR_USERNAME,
                "name": UNKNOWN_AUTHOR_NAME,
                "actor_type": "unknown",
                "role": None,
                "classification_basis": "default:missing_author",
                "source_actor_type": None,
                "is_manual": 0,
                "in_source": 1,
            },
        )
    return changed


def _is_service_actor(row: sqlite3.Row) -> bool:
    return (
        row["actor_id"] == UNKNOWN_AUTHOR_ID
        and row["username"] == UNKNOWN_AUTHOR_USERNAME
        and row["actor_type"] == "unknown"
        and row["is_manual"] == 0
    )


def _next_retired_id(used_ids: set[int]) -> int:
    """Архивный actor_id: отрицательные значения не пересекаются с id GitLab."""
    candidate = -1
    while candidate in used_ids:
        candidate -= 1
    return candidate


def _unique_retired_username(base: str, new_id: int, used_usernames: set[str]) -> str:
    candidate = f"{base}#{new_id}"
    suffix = 1
    while candidate in used_usernames:
        suffix += 1
        candidate = f"{base}#{new_id}-{suffix}"
    return candidate


def _migrate_reserved_actors(
    conn: sqlite3.Connection, data: Dataset
) -> tuple[int, list[str]]:
    """Освободить зарезервированные actor_id=0 и username unknown-author.

    До контракта 1.1.0 эти значения могли принадлежать настоящим пользователям.
    Такого пользователя переносим на отрицательный архивный actor_id и/или
    переименовываем, сохраняя ручную классификацию и журнал. Отрицательные id
    не пересекаются с будущими id GitLab, поэтому классификация не перейдёт
    другому пользователю. Если положительный id с ручным решением уже занят
    во входном датасете другим username, старую строку тоже переносим в архив.
    На каждой загрузке также переименовываем архивных/ручных акторов вне среза,
    чей username снова появился во входном датасете.
    """
    rows = conn.execute("SELECT * FROM actors ORDER BY actor_id").fetchall()
    source_users = {u.id: u for u in data.users}
    source_usernames = {u.username for u in data.users}
    conflicts: list[tuple[str, sqlite3.Row]] = []
    for row in rows:
        reserved = (
            row["actor_id"] == UNKNOWN_AUTHOR_ID
            or row["username"] == UNKNOWN_AUTHOR_USERNAME
        )
        if reserved and not _is_service_actor(row):
            user = source_users.get(row["actor_id"])
            if user is not None and user.username != row["username"]:
                conflicts.append(("identity", row))
            else:
                conflicts.append(("reserved", row))
            continue
        user = source_users.get(row["actor_id"])
        if user is not None and row["is_manual"] and row["username"] != user.username:
            conflicts.append(("identity", row))
            continue
        # Ручной/архивный актор вне текущего среза не должен занимать username,
        # который появился во входном датасете: переименовываем его при каждой загрузке.
        if (
            row["is_manual"]
            and row["actor_id"] not in source_users
            and row["username"] in source_usernames
        ):
            conflicts.append(("username", row))
    if not conflicts:
        return 0, []

    used_ids = (
        {row["actor_id"] for row in rows} | set(source_users) | {UNKNOWN_AUTHOR_ID}
    )
    used_usernames = {row["username"] for row in rows} | source_usernames
    changed = 0
    warnings: list[str] = []
    for kind, row in conflicts:
        old_id = row["actor_id"]
        if kind == "reserved" and row["is_manual"] == 0 and old_id not in source_users:
            # Не ручное решение и не пользователь текущего среза: просто убираем
            # старую строку, чтобы служебный актор занял actor_id = 0.
            conn.execute("DELETE FROM actors WHERE actor_id = ?", (old_id,))
            changed += 1
            warnings.append(
                f"Удалён устаревший пользователь {row['username']!r} с actor_id={old_id}:"
                " значение зарезервировано за служебным актором"
            )
            continue
        new_id = old_id
        if old_id == UNKNOWN_AUTHOR_ID or kind == "identity":
            new_id = _next_retired_id(used_ids)
            used_ids.add(new_id)
        new_username = row["username"]
        if new_username == UNKNOWN_AUTHOR_USERNAME or new_username in source_usernames:
            new_username = _unique_retired_username(
                row["username"], new_id, used_usernames
            )
            used_usernames.add(new_username)
        if new_id != old_id:
            conn.execute(
                "UPDATE merge_requests SET author_id = ? WHERE author_id = ?",
                (new_id, old_id),
            )
            conn.execute(
                "UPDATE actor_classification_log SET actor_id = ? WHERE actor_id = ?",
                (new_id, old_id),
            )
        conn.execute(
            "UPDATE actors SET actor_id = ?, username = ?, in_source = 0 WHERE actor_id = ?",
            (new_id, new_username, old_id),
        )
        changed += 1
        if new_id != old_id:
            reason = (
                "зарезервированным actor_id=0"
                if old_id == UNKNOWN_AUTHOR_ID
                else f"actor_id={old_id}, который во входном датасете занят другим пользователем"
            )
            warnings.append(
                f"Пользователь {row['username']!r} с {reason}"
                f" перенесён в архивный actor_id={new_id}; классификация сохранена"
            )
        if new_username != row["username"]:
            warnings.append(
                f"Пользователь actor_id={new_id} переименован из {row['username']!r}"
                f" в {new_username!r}: имя занято во входном датасете или зарезервировано"
            )
    return changed, warnings


def _sync_actor_presence(conn: sqlite3.Connection, data: Dataset) -> int:
    """Отметить in_source = 0 у акторов, сохранённых только ради ручной классификации."""
    ids = _actor_ids(data)
    if not ids:
        return conn.execute("UPDATE actors SET in_source = 0 WHERE in_source = 1").rowcount
    placeholders = ", ".join("?" for _ in ids)
    return conn.execute(
        f"UPDATE actors SET in_source = 0"
        f" WHERE in_source = 1 AND actor_id NOT IN ({placeholders})",
        tuple(ids),
    ).rowcount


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
    known = {u.id for u in data.users}
    return sum(
        _upsert(
            conn,
            "merge_requests",
            ("project_id", "iid"),
            {
                "mr_id": m.id,
                "project_id": m.project_id,
                "iid": m.iid,
                "author_id": _author_id(m, known),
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


def _pipeline_id(mr_iid: int, run_seq: int) -> str:
    """Синтетический стабильный ключ запуска: в исходных данных id запуска нет."""
    return f"pipeline:{mr_iid}:{run_seq}"


def _pipeline_rows(data: Dataset) -> list[dict]:
    """Строки pipeline_results с run_seq по порядку в файле и признаком is_latest."""
    rows: list[dict] = []
    seen: Counter = Counter()
    latest: dict[int, str] = {}
    for pipe in data.pipelines:
        seen[pipe.mr_iid] += 1
        run_seq = seen[pipe.mr_iid]
        pipeline_id = _pipeline_id(pipe.mr_iid, run_seq)
        latest[pipe.mr_iid] = pipeline_id  # последний по run_seq
        rows.append(
            {
                "pipeline_id": pipeline_id,
                "mr_iid": pipe.mr_iid,
                "run_seq": run_seq,
                "status": pipe.status,
                "lint_status": pipe.lint_status,
                "test_status": pipe.test_status,
                "sast_status": pipe.sast_status,
            }
        )
    for row in rows:
        row["is_latest"] = int(latest[row["mr_iid"]] == row["pipeline_id"])
    return rows


def _load_discussions(conn: sqlite3.Connection, data: Dataset) -> int:
    mr_id_by_iid = {m.iid: m.id for m in data.merge_requests}
    return sum(
        _upsert(
            conn,
            "discussions",
            ("discussion_id",),
            {
                "discussion_id": d.id,
                "mr_id": mr_id_by_iid[d.mr_iid],
                "individual_note": int(d.individual_note),
                "notes_count": len(d.notes),
            },
        )
        for d in data.discussions
    )


def _load_discussion_notes(conn: sqlite3.Connection, data: Dataset) -> int:
    mr_id_by_iid = {m.iid: m.id for m in data.merge_requests}
    changed = 0
    for d in data.discussions:
        for note in d.notes:
            resolved_by = note.resolved_by
            changed += _upsert(
                conn,
                "discussion_notes",
                ("note_id",),
                {
                    "note_id": note.id,
                    "discussion_id": d.id,
                    "mr_id": mr_id_by_iid[d.mr_iid],
                    "author_id": _note_author_id(note),
                    "author_username": note.author.username,
                    "body": note.body,
                    "created_at": db.utc_iso(note.created_at),
                    "is_system": int(note.system),
                    "resolvable": int(note.resolvable),
                    "resolved": int(note.resolved),
                    "resolved_by_id": resolved_by.id if resolved_by else None,
                    "resolved_by_username": resolved_by.username if resolved_by else None,
                },
            )
    return changed


def _load_pipelines(conn: sqlite3.Connection, data: Dataset) -> int:
    mr_id_by_iid = {m.iid: m.id for m in data.merge_requests}
    changed = 0
    for row in _pipeline_rows(data):
        changed += _upsert(
            conn,
            "pipeline_results",
            ("pipeline_id",),
            {
                "pipeline_id": row["pipeline_id"],
                "mr_id": mr_id_by_iid[row["mr_iid"]],
                "run_seq": row["run_seq"],
                "status": row["status"],
                "lint_status": row["lint_status"],
                "test_status": row["test_status"],
                "sast_status": row["sast_status"],
                "is_latest": row["is_latest"],
            },
        )
    return changed


def _delete_missing(conn: sqlite3.Connection, data: Dataset) -> Counter:
    """Удалить записи, которых нет в файле. Вернуть число удалённых по таблицам."""
    removed: Counter = Counter()
    # FR-4: треды, комментарии и запуски проверок, пропавшие из среза.
    # Комментарии удаляются раньше тредов, чтобы счётчики не задваивались.
    note_ids = {note.id for d in data.discussions for note in d.notes}
    for (note_id,) in conn.execute("SELECT note_id FROM discussion_notes").fetchall():
        if note_id not in note_ids:
            removed["discussion_notes"] += conn.execute(
                "DELETE FROM discussion_notes WHERE note_id = ?", (note_id,)
            ).rowcount
    disc_ids = {d.id for d in data.discussions}
    for (disc_id,) in conn.execute("SELECT discussion_id FROM discussions").fetchall():
        if disc_id not in disc_ids:
            removed["discussions"] += conn.execute(
                "DELETE FROM discussions WHERE discussion_id = ?", (disc_id,)
            ).rowcount
    pipe_ids = {row["pipeline_id"] for row in _pipeline_rows(data)}
    for (pipeline_id,) in conn.execute("SELECT pipeline_id FROM pipeline_results").fetchall():
        if pipeline_id not in pipe_ids:
            removed["pipeline_results"] += conn.execute(
                "DELETE FROM pipeline_results WHERE pipeline_id = ?", (pipeline_id,)
            ).rowcount

    mr_keys = {(m.project_id, m.iid) for m in data.merge_requests}
    for row in conn.execute("SELECT mr_id, project_id, iid FROM merge_requests").fetchall():
        if (row["project_id"], row["iid"]) not in mr_keys:
            for table in ("mr_changes", "merge_requests"):
                removed[table] += conn.execute(
                    f"DELETE FROM {table} WHERE mr_id = ?", (row["mr_id"],)
                ).rowcount

    references = (
        ("releases", "tag", {r.tag for r in data.releases}, ""),
        ("projects", "project_id", {p.id for p in data.projects}, ""),
        # актор с ручным решением остаётся, чтобы решение не потерялось
        ("actors", "actor_id", _actor_ids(data), " WHERE is_manual = 0"),
    )
    for table, column, keys, condition in references:
        for (key,) in conn.execute(f"SELECT {column} FROM {table}{condition}").fetchall():
            if key not in keys:
                removed[table] += conn.execute(
                    f"DELETE FROM {table} WHERE {column} = ?", (key,)
                ).rowcount
    return +removed  # без нулевых счётчиков


def _delete_facts(conn: sqlite3.Connection) -> int:
    """Очистка для --reload. Акторы, их решения и журнал не трогаются."""
    return sum(
        conn.execute(f"DELETE FROM {table}").rowcount
        for table in (
            "discussion_notes",
            "discussions",
            "pipeline_results",
            "mr_changes",
            "merge_requests",
            "releases",
            "projects",
        )
    )


def _warnings(conn: sqlite3.Connection, data: Dataset, removed: Counter) -> list[str]:
    warnings = []
    if removed:
        counts = ", ".join(f"{table}={count}" for table, count in removed.items())
        warnings.append(f"Удалены записи, которых нет в файле: {counts}")
    in_source = _actor_ids(data)
    kept = [
        row["username"]
        for row in conn.execute("SELECT actor_id, username FROM actors WHERE is_manual = 1")
        if row["actor_id"] not in in_source
    ]
    if kept:
        warnings.append(
            "Нет в файле, но сохранены из-за ручной переклассификации: " + ", ".join(kept)
        )
    return warnings


def _write_meta(conn: sqlite3.Connection, report: dict, data_changed: bool) -> None:
    meta = {
        "source_file": report["source_file"],
        "source_sha256": report["source_sha256"],
        "contract_version": CONTRACT_VERSION,
        "dq_status": report["status"],
        "dq_error_count": str(report["error_count"]),
        "dq_warning_count": str(report["warning_count"]),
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
        with db.transaction(conn):
            # ссылки проверяются при COMMIT: переименованный тег меняется в два шага
            conn.execute("PRAGMA defer_foreign_keys = ON")
            # схема и миграции откатываются вместе с данными при ошибке загрузки
            db.apply_schema(conn)
            migrated, migration_warnings = _migrate_reserved_actors(conn, data)
            changed = migrated
            removed = _delete_missing(conn, data)
            changed += sum(removed.values())
            if reload:
                changed += _delete_facts(conn)
            changed += _load_actors(conn, data, report["source_sha256"])
            changed += _sync_actor_presence(conn, data)
            changed += _load_projects(conn, data)
            changed += _load_releases(conn, data)
            changed += _load_merge_requests(conn, data)
            changed += _load_changes(conn, data)
            changed += _load_discussions(conn, data)
            changed += _load_discussion_notes(conn, data)
            changed += _load_pipelines(conn, data)
            _write_meta(conn, report, data_changed=changed > 0)
            warnings = [
                *migration_warnings,
                *_warnings(conn, data, removed),
                *dq_checks.warning_lines(report),
            ]
        rows = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
        fr4_rows = {
            t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in FR4_TABLES
        }
    finally:
        conn.close()

    return {
        "db_path": str(db_path),
        "source_sha256": report["source_sha256"],
        "changed_rows": changed,
        "rows": rows,
        "fr4_rows": fr4_rows,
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
    print("Строк FR-4: " + ", ".join(f"{k}={v}" for k, v in summary["fr4_rows"].items()))
    print(f"Изменено строк: {summary['changed_rows']}")
    for warning in summary["warnings"]:
        print(f"ВНИМАНИЕ: {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
