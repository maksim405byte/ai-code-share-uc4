"""Регрессионные тесты по замечаниям ревью PR #10 (FR-4 / контракт 1.1.0)."""

import json
import sqlite3
from pathlib import Path

import pytest

from etl import db
from etl.classify import reclassify
from etl.dq_checks import check_source
from etl.load import load

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "mini_fr4.json"


def raw_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def write_source(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def check(data: dict) -> dict:
    return check_source(json.dumps(data, ensure_ascii=False).encode(), "review.json")[1]


def warning_ids(report: dict) -> set[str]:
    return {c["id"] for c in report["checks"] if c["status"] == "warning"}


def rows(conn, sql: str, *params) -> list[tuple]:
    return [tuple(row) for row in conn.execute(sql, params)]


def make_missing_mr_author(data: dict) -> None:
    next(m for m in data["merge_requests"] if m["iid"] == 1)["author"] = None


def insert_legacy_actor(
    db_path: Path,
    actor_id: int,
    username: str,
    actor_type: str = "ai_agent",
    is_manual: int = 1,
) -> None:
    """Создать строку так, как её могла оставить БД до контракта 1.1.0."""
    conn = db.connect(db_path)
    try:
        db.apply_schema(conn)
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO actors (actor_id, username, name, actor_type, role,"
                " classification_basis, source_actor_type, is_manual, in_source)"
                " VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 0)",
                (
                    actor_id,
                    username,
                    username,
                    actor_type,
                    "manual_reclassification: старый тест",
                    "human",
                    is_manual,
                ),
            )
            if is_manual:
                conn.execute(
                    "INSERT INTO actor_classification_log"
                    " (actor_id, old_type, new_type, reason, changed_at)"
                    " VALUES (?, 'human', ?, 'старый тест', '2026-01-01T00:00:00Z')",
                    (actor_id, actor_type),
                )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Ручная классификация реального пользователя с actor_id = 0
# ---------------------------------------------------------------------------


def test_manual_classification_of_legacy_actor_zero_is_preserved(tmp_path):
    db_path = tmp_path / "old.db"
    insert_legacy_actor(db_path, 0, "legacy-zero", actor_type="ai_agent")

    data = raw_fixture()
    make_missing_mr_author(data)
    source = write_source(tmp_path / "source.json", data)

    summary = load(source, db_path, tmp_path / "dq.json")
    assert any("actor_id=0" in w and "перенесён" in w for w in summary["warnings"])

    conn = db.connect(db_path)
    try:
        # Служебный актор занял actor_id = 0.
        assert rows(
            conn,
            "SELECT username, actor_type, is_manual, in_source FROM actors WHERE actor_id = 0",
        ) == [("unknown-author", "unknown", 0, 1)]
        # Настоящий пользователь сохранён на другом id вместе с ручным решением.
        legacy = rows(
            conn,
            "SELECT actor_id, actor_type, is_manual, in_source FROM actors"
            " WHERE username = 'legacy-zero'",
        )
        assert len(legacy) == 1
        new_id, actor_type, is_manual, in_source = legacy[0]
        assert new_id != 0
        assert (actor_type, is_manual, in_source) == ("ai_agent", 1, 0)
        # Журнал переклассификации следует за перенесённым актором.
        assert rows(
            conn,
            "SELECT actor_id, old_type, new_type, reason FROM actor_classification_log",
        ) == [(new_id, "human", "ai_agent", "старый тест")]
        assert rows(conn, "PRAGMA foreign_key_check") == []
    finally:
        conn.close()

    # Повторная загрузка ничего не меняет.
    assert load(source, db_path, tmp_path / "dq.json")["changed_rows"] == 0


def test_legacy_actor_zero_migration_updates_merge_request_references(tmp_path):
    db_path = tmp_path / "old.db"
    data = raw_fixture()
    source = write_source(tmp_path / "base.json", data)
    load(source, db_path, tmp_path / "dq0.json")

    insert_legacy_actor(db_path, 0, "legacy-zero", actor_type="human", is_manual=1)
    conn = db.connect(db_path)
    try:
        with db.transaction(conn):
            conn.execute("UPDATE merge_requests SET author_id = 0 WHERE iid = 1")
    finally:
        conn.close()

    make_missing_mr_author(data)
    source = write_source(tmp_path / "source.json", data)
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(conn, "PRAGMA foreign_key_check") == []
        assert rows(conn, "SELECT author_id FROM merge_requests WHERE iid = 1") == [(0,)]
        assert rows(conn, "SELECT actor_type FROM actors WHERE actor_id = 0") == [("unknown",)]
        legacy = rows(
            conn,
            "SELECT actor_id, actor_type, is_manual FROM actors WHERE username = 'legacy-zero'",
        )
        assert len(legacy) == 1
        assert legacy[0][0] != 0
        assert legacy[0][1:] == ("human", 1)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Старый пользователь с именем unknown-author
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("reload", [False, True])
def test_legacy_user_named_unknown_author_does_not_break_migration(tmp_path, reload):
    db_path = tmp_path / "old.db"
    insert_legacy_actor(db_path, 42, "unknown-author", actor_type="human", is_manual=1)

    data = raw_fixture()
    make_missing_mr_author(data)
    source = write_source(tmp_path / "source.json", data)

    summary = load(source, db_path, tmp_path / "dq.json", reload=reload)
    assert any("переименован" in w for w in summary["warnings"])

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT username, actor_type, is_manual FROM actors WHERE actor_id = 0",
        ) == [("unknown-author", "unknown", 0)]
        legacy = rows(
            conn,
            "SELECT actor_id, username, actor_type, is_manual, in_source"
            " FROM actors WHERE actor_id = 42",
        )
        assert len(legacy) == 1
        actor_id, username, actor_type, is_manual, in_source = legacy[0]
        assert actor_id == 42
        assert username != "unknown-author"
        assert (actor_type, is_manual, in_source) == ("human", 1, 0)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. E5: служебный id не должен считаться самостоятельным исправлением
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("resolved_by", [None, {"id": None}, {"id": 0, "username": "unknown-author"}])
def test_unknown_author_and_unknown_resolver_are_not_self_resolved(tmp_path, resolved_by):
    data = raw_fixture()
    make_missing_mr_author(data)
    data["discussions"][0]["notes"][0]["resolved_by"] = resolved_by

    report = check(data)
    assert report["status"] == "passed"
    assert report["info"]["self_resolved_threads"] == 0

    source = write_source(tmp_path / "source.json", data)
    db_path = tmp_path / "test.db"
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT mr_author_id, resolved_by_id, resolved_by_known, resolver_state,"
            " is_self_resolved, is_external_resolved"
            " FROM v_thread_facts WHERE discussion_id = 'disc-1'",
        ) == [(0, None, 0, "unknown_resolver", 0, 0)]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. Пустой автор комментария
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("author", [{}, {"id": None}, {"id": None, "username": None}])
def test_empty_note_author_is_stored_as_unknown(tmp_path, author):
    data = raw_fixture()
    data["discussions"][0]["notes"][0]["author"] = author

    report = check(data)
    assert report["status"] == "passed"
    assert "note_author_exists" in warning_ids(report)

    source = write_source(tmp_path / "source.json", data)
    db_path = tmp_path / "test.db"
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT author_id, author_username FROM discussion_notes WHERE note_id = 1",
        ) == [(0, author.get("username"))]
        assert rows(
            conn,
            "SELECT username, actor_type FROM actors WHERE actor_id = 0",
        ) == [("unknown-author", "unknown")]
    finally:
        conn.close()

    assert load(source, db_path, tmp_path / "dq.json")["changed_rows"] == 0


# ---------------------------------------------------------------------------
# 5. Пустой ID автора разрешения
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("resolved_by", [{}, {"id": None}, {"id": None, "username": "ghost"}])
def test_empty_resolver_id_does_not_raise_and_is_unknown_resolver(tmp_path, resolved_by):
    data = raw_fixture()
    data["discussions"][0]["notes"][0]["resolved_by"] = resolved_by

    report = check(data)  # не должен падать с TypeError при сортировке
    assert report["status"] == "passed"
    assert "resolved_by_consistency" in warning_ids(report)

    source = write_source(tmp_path / "source.json", data)
    db_path = tmp_path / "test.db"
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT resolved_by_id, resolved_by_known, resolver_state,"
            " is_unknown_resolver, is_self_resolved"
            " FROM v_thread_facts WHERE discussion_id = 'disc-1'",
        ) == [(None, 0, "unknown_resolver", 1, 0)]
    finally:
        conn.close()


def test_one_empty_and_one_known_resolver_is_unknown_not_ambiguous(tmp_path):
    data = raw_fixture()
    # В disc-7 два разрешённых замечания: у второго автор разрешения не указан.
    data["discussions"][6]["notes"][1]["resolved_by"] = {"id": None}

    report = check(data)
    assert report["status"] == "passed"
    # disc-7 больше не неоднозначный: один подтверждённый автор и один неизвестный
    assert report["info"]["ambiguous_resolver_threads"] == 0
    assert report["info"]["unknown_resolver_threads"] == 2

    source = write_source(tmp_path / "source.json", data)
    db_path = tmp_path / "test.db"
    load(source, db_path, tmp_path / "dq.json")
    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT resolver_state, is_unknown_resolver, is_ambiguous_resolver"
            " FROM v_thread_facts WHERE discussion_id = 'disc-7'",
        ) == [("unknown_resolver", 1, 0)]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. Воспроизводимость покрытия E5 в новой и ранее использованной БД
# ---------------------------------------------------------------------------


def test_e5_coverage_is_same_in_fresh_and_reused_db(tmp_path):
    data = raw_fixture()
    source = write_source(tmp_path / "source.json", data)
    query = (
        "SELECT discussion_id, eligible, resolved, resolved_by_id, resolved_by_known,"
        " resolver_state, is_self_resolved, is_unknown_resolver, is_ambiguous_resolver"
        " FROM v_thread_facts ORDER BY discussion_id"
    )

    fresh_path = tmp_path / "fresh.db"
    load(source, fresh_path, tmp_path / "dq1.json")
    fresh_conn = db.connect(fresh_path)
    try:
        fresh = rows(fresh_conn, query)
    finally:
        fresh_conn.close()

    reused_path = tmp_path / "reused.db"
    load(source, reused_path, tmp_path / "dq2.json")
    # В старой БД остался ручной актор с id, совпадающим с неизвестным
    # автором разрешения из disc-6 (id = 99 нет в users).
    insert_legacy_actor(reused_path, 99, "legacy-reviewer", actor_type="human", is_manual=1)
    load(source, reused_path, tmp_path / "dq2.json", reload=True)
    reused_conn = db.connect(reused_path)
    try:
        reused = rows(reused_conn, query)
        assert rows(
            reused_conn,
            "SELECT actor_id, is_manual, in_source FROM actors WHERE actor_id = 99",
        ) == [(99, 1, 0)]
    finally:
        reused_conn.close()

    assert reused == fresh


# ---------------------------------------------------------------------------
# Миграция схемы: старая таблица actors без in_source
# ---------------------------------------------------------------------------


def test_apply_schema_adds_in_source_to_old_actors_table(tmp_path):
    path = tmp_path / "old-schema.db"
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE actors (
                actor_id             INTEGER PRIMARY KEY,
                username             TEXT NOT NULL UNIQUE,
                name                 TEXT,
                actor_type           TEXT NOT NULL,
                role                 TEXT,
                classification_basis TEXT NOT NULL,
                source_actor_type    TEXT,
                is_manual            INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.commit()
        db.apply_schema(conn)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(actors)")}
        assert "in_source" in columns
        assert rows(conn, "SELECT COUNT(*) FROM v_thread_facts") == [(0,)]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Повторное ревью: идентичность, порядок миграции, коллизии имён, атомарность
# ---------------------------------------------------------------------------


def test_migrated_actor_id_does_not_capture_future_user(tmp_path):
    db_path = tmp_path / "old.db"
    insert_legacy_actor(db_path, 0, "legacy-zero", actor_type="ai_agent", is_manual=1)

    data = raw_fixture()
    make_missing_mr_author(data)
    source = write_source(tmp_path / "s1.json", data)
    load(source, db_path, tmp_path / "dq1.json")

    conn = db.connect(db_path)
    try:
        migrated_id = rows(
            conn, "SELECT actor_id FROM actors WHERE username = 'legacy-zero'"
        )[0][0]
    finally:
        conn.close()
    assert migrated_id < 0

    # Следующий срез вводит нового пользователя с id, который раньше был бы max_id + 1.
    new_user_id = max(u["id"] for u in raw_fixture()["users"]) + 1
    assert migrated_id != new_user_id
    data2 = raw_fixture()
    data2["users"].append(
        {
            "id": new_user_id,
            "username": "new-user",
            "name": "Новый пользователь",
            "actor_type": "human",
            "role": "Developer",
        }
    )
    source2 = write_source(tmp_path / "s2.json", data2)
    load(source2, db_path, tmp_path / "dq2.json")

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT actor_type, is_manual FROM actors WHERE actor_id = ?",
            new_user_id,
        ) == [("human", 0)]
        assert rows(
            conn,
            "SELECT actor_type, is_manual, in_source FROM actors WHERE actor_id = ?",
            migrated_id,
        ) == [("ai_agent", 1, 0)]
    finally:
        conn.close()


def test_manual_actor_id_reused_by_other_username_is_archived(tmp_path):
    db_path = tmp_path / "test.db"
    data = raw_fixture()
    source = write_source(tmp_path / "base.json", data)
    load(source, db_path, tmp_path / "dq0.json")
    conn = db.connect(db_path)
    try:
        assert reclassify(conn, "ci-bot", "ai_agent", "Подтверждено")
    finally:
        conn.close()

    data["users"][3]["username"] = "new-bot"
    data["users"][3]["actor_type"] = "human"
    source2 = write_source(tmp_path / "reuse.json", data)
    summary = load(source2, db_path, tmp_path / "dq.json")
    assert any("перенесён" in w for w in summary["warnings"])

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT actor_type, is_manual FROM actors WHERE actor_id = 4",
        ) == [("human", 0)]
        archived = rows(
            conn,
            "SELECT actor_id, actor_type, is_manual, in_source FROM actors"
            " WHERE username = 'ci-bot'",
        )
        assert len(archived) == 1
        assert archived[0][0] < 0
        assert archived[0][1:] == ("ai_agent", 1, 0)
    finally:
        conn.close()


def test_legacy_manual_user_with_all_reserved_values_survives_delete(tmp_path):
    db_path = tmp_path / "old.db"
    insert_legacy_actor(db_path, 0, "unknown-author", actor_type="human", is_manual=1)

    # Служебный актор не нужен: MR и комментарии имеют известных авторов.
    data = raw_fixture()
    source = write_source(tmp_path / "source.json", data)
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(conn, "SELECT COUNT(*) FROM actors WHERE actor_id = 0") == [(0,)]
        legacy = rows(
            conn,
            "SELECT actor_id, username, actor_type, is_manual, in_source FROM actors",
        )
        assert len(legacy) == 5  # 4 пользователя из users + сохранённый ручной актор
        archived = next(row for row in legacy if row[3] == 1)
        assert archived[0] < 0
        assert archived[1] != "unknown-author"
        assert archived[2:] == ("human", 1, 0)
    finally:
        conn.close()


def test_renamed_legacy_username_avoids_input_dataset_usernames(tmp_path):
    db_path = tmp_path / "old.db"
    insert_legacy_actor(db_path, 42, "unknown-author", actor_type="human", is_manual=1)

    data = raw_fixture()
    data["users"].append(
        {
            "id": 5,
            "username": "unknown-author#42",
            "name": "Занятое имя",
            "actor_type": "human",
            "role": None,
        }
    )
    source = write_source(tmp_path / "source.json", data)
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        legacy_username = rows(
            conn, "SELECT username FROM actors WHERE actor_id = 42"
        )[0][0]
        assert legacy_username != "unknown-author"
        assert legacy_username != "unknown-author#42"
        assert rows(
            conn, "SELECT username FROM actors WHERE actor_id = 5"
        ) == [("unknown-author#42",)]
    finally:
        conn.close()


def test_failed_load_rolls_back_schema_migration(tmp_path):
    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE actors (
                actor_id             INTEGER PRIMARY KEY,
                username             TEXT NOT NULL UNIQUE,
                name                 TEXT,
                actor_type           TEXT NOT NULL CHECK (actor_type IN ('human')),
                role                 TEXT,
                classification_basis TEXT NOT NULL,
                source_actor_type    TEXT,
                is_manual            INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    data = raw_fixture()  # ai_agent нарушит CHECK старой таблицы actors
    source = write_source(tmp_path / "conflict.json", data)
    with pytest.raises(sqlite3.IntegrityError):
        load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(actors)")}
        assert "in_source" not in columns
        views = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'")
        }
        assert "v_thread_facts" not in views
        assert rows(conn, "SELECT COUNT(*) FROM actors") == [(0,)]
    finally:
        conn.close()


def test_negative_user_id_is_rejected():
    data = raw_fixture()
    data["users"][0]["id"] = -1
    report = check(data)
    failed = {c["id"] for c in report["checks"] if c["status"] == "failed"}
    assert report["status"] == "failed"
    assert "actor_reserved_values" in failed


@pytest.mark.parametrize("reload", [False, True])
def test_archived_manual_actor_username_conflict_is_resolved_on_later_load(
    tmp_path, reload
):
    db_path = tmp_path / "test.db"
    data = raw_fixture()
    load(write_source(tmp_path / "base.json", data), db_path, tmp_path / "dq0.json")
    conn = db.connect(db_path)
    try:
        assert reclassify(conn, "ci-bot", "ai_agent", "Подтверждено")
    finally:
        conn.close()

    # Пользователь id=4 сменил username: ручная классификация уходит в архив.
    data2 = raw_fixture()
    data2["users"][3]["username"] = "new-bot"
    load(write_source(tmp_path / "renamed.json", data2), db_path, tmp_path / "dq1.json")
    conn = db.connect(db_path)
    try:
        archived_id = rows(
            conn,
            "SELECT actor_id FROM actors WHERE username = 'ci-bot' AND is_manual = 1",
        )[0][0]
        assert archived_id < 0
    finally:
        conn.close()

    # В следующем срезе снова появляется пользователь с именем ci-bot.
    data3 = raw_fixture()
    data3["users"][3]["username"] = "new-bot"
    data3["users"].append(
        {
            "id": 5,
            "username": "ci-bot",
            "name": "Новый CI",
            "actor_type": "human",
            "role": None,
        }
    )
    source3 = write_source(tmp_path / "ci-bot-returns.json", data3)
    summary = load(source3, db_path, tmp_path / "dq2.json", reload=reload)
    assert any("переименован" in w for w in summary["warnings"])

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT username, actor_type, is_manual, in_source FROM actors"
            " WHERE actor_id = 5",
        ) == [("ci-bot", "human", 0, 1)]
        archived = rows(
            conn,
            "SELECT actor_id, username, actor_type, is_manual, in_source"
            " FROM actors WHERE is_manual = 1",
        )
        assert len(archived) == 1
        actor_id, username, actor_type, is_manual, in_source = archived[0]
        assert actor_id == archived_id
        assert username != "ci-bot"
        assert username.startswith("ci-bot#")
        assert (actor_type, is_manual, in_source) == ("ai_agent", 1, 0)
        assert rows(
            conn,
            "SELECT actor_id, old_type, new_type, reason FROM actor_classification_log",
        ) == [(archived_id, "unknown", "ai_agent", "Подтверждено")]
    finally:
        conn.close()


def test_one_known_and_one_unknown_resolver_is_unknown_resolver(tmp_path):
    data = raw_fixture()
    # disc-7: один подтверждённый автор разрешения и один отсутствующий в users.
    data["discussions"][6]["notes"][1]["resolved_by"] = {
        "id": 99,
        "username": "external",
    }

    report = check(data)
    assert report["status"] == "passed"
    assert "thread_resolver_ambiguous" not in warning_ids(report)
    assert report["info"]["ambiguous_resolver_threads"] == 0
    assert report["info"]["unknown_resolver_threads"] == 2

    source = write_source(tmp_path / "source.json", data)
    db_path = tmp_path / "test.db"
    load(source, db_path, tmp_path / "dq.json")

    conn = db.connect(db_path)
    try:
        assert rows(
            conn,
            "SELECT resolved_by_id, resolved_by_known, resolver_state,"
            " is_unknown_resolver, is_ambiguous_resolver, is_self_resolved"
            " FROM v_thread_facts WHERE discussion_id = 'disc-7'",
        ) == [(None, 0, "unknown_resolver", 1, 0, 0)]
    finally:
        conn.close()
