import pytest

from etl import db
from etl.classify import classify, main, reclassify, reset_classification


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("human", "human"),
        (" AI_Agent ", "ai_agent"),
        ("unknown", "unknown"),
        (None, "unknown"),
        ("", "unknown"),
        ("robot", "unknown"),
        (1, "unknown"),
    ],
)
def test_classify(raw, expected):
    assert classify(raw)[0] == expected


@pytest.fixture
def conn(mini, run_load, db_path):
    run_load(mini)
    connection = db.connect(db_path)
    yield connection
    connection.close()


def lines_by_type(query) -> dict:
    return dict(
        query(
            "SELECT actor_type, SUM(changed_lines) FROM v_mr_lines"
            " WHERE state = 'merged' GROUP BY 1"
        )
    )


def test_reclassify_logs_and_keeps_mrs(conn, query, dump):
    before = dump("merge_requests", "mr_changes")
    assert reclassify(conn, "ci-bot", "ai_agent", "Подтверждено куратором")
    assert dump("merge_requests", "mr_changes") == before
    assert lines_by_type(query) == {"ai_agent": 600, "human": 250, "unknown": 150}
    assert query("SELECT actor_id, old_type, new_type, reason FROM actor_classification_log") == [
        (4, "unknown", "ai_agent", "Подтверждено куратором")
    ]


def test_same_type_is_not_logged(conn, query):
    assert not reclassify(conn, 4, "unknown", "проверка")
    assert query("SELECT COUNT(*) FROM actor_classification_log") == [(0,)]


@pytest.mark.parametrize(("new_type", "reason"), [("bot", "причина"), ("human", "  ")])
def test_invalid_input_is_rejected(conn, new_type, reason):
    with pytest.raises(ValueError):
        reclassify(conn, "ci-bot", new_type, reason)


def test_unknown_actor_is_rejected(conn):
    with pytest.raises(LookupError):
        reclassify(conn, "nobody", "human", "причина")


@pytest.mark.parametrize("reload", [False, True])
def test_manual_decision_survives_load(conn, mini, run_load, query, reload):
    reclassify(conn, "ci-bot", "ai_agent", "Подтверждено")
    run_load(mini, reload=reload)
    assert query("SELECT actor_type, is_manual FROM actors WHERE actor_id = 4") == [("ai_agent", 1)]
    assert query("SELECT COUNT(*) FROM actor_classification_log") == [(1,)]


def test_reset_returns_to_source_marking(conn, query):
    reclassify(conn, "ci-bot", "ai_agent", "ошибка")
    assert reset_classification(conn, "ci-bot", "отмена")
    assert query(
        "SELECT actor_type, classification_basis, is_manual FROM actors WHERE actor_id = 4"
    ) == [("unknown", "users.actor_type=unknown", 0)]
    assert query("SELECT COUNT(*) FROM actor_classification_log") == [(2,)]


@pytest.mark.parametrize("reload", [False, True])
def test_source_marking_change_is_logged(mini, run_load, query, reload):
    run_load(mini)
    mini["users"][3]["actor_type"] = "ai_agent"
    run_load(mini, reload=reload)
    assert query("SELECT actor_id, old_type, new_type FROM actor_classification_log") == [
        (4, "unknown", "ai_agent")
    ]


def test_cli(mini, run_load, db_path, capsys):
    run_load(mini)
    db_args = ["--db", str(db_path)]
    assert main([*db_args, "set", "ci-bot", "human", "--reason", "тест"]) == 0
    assert main([*db_args, "log"]) == 0
    assert "unknown -> human" in capsys.readouterr().out
    assert main([*db_args, "set", "nobody", "human", "--reason", "тест"]) == 1


def test_cli_without_db(tmp_path):
    assert main(["--db", str(tmp_path / "no.db"), "log"]) == 2


def test_service_actor_cannot_be_reclassified(mini, run_load, db_path):
    next(m for m in mini["merge_requests"] if m["iid"] == 1)["author"] = None
    run_load(mini)
    connection = db.connect(db_path)
    try:
        for call in (
            lambda: reclassify(connection, 0, "human", "причина"),
            lambda: reclassify(connection, "unknown-author", "ai_agent", "причина"),
            lambda: reset_classification(connection, 0, "причина"),
        ):
            with pytest.raises(ValueError, match="Служебный актор"):
                call()
    finally:
        connection.close()
