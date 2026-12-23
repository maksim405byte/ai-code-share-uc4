"""Сверка загруженной БД с контрольными значениями ТЗ команды (раздел 4).

Это проверка данных У1. Независимый эталон долей строит участник 5.
"""

import hashlib

import pytest

from etl import db
from etl.config import DEFAULT_SOURCE
from etl.load import load


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    path = tmp_path_factory.mktemp("real")
    source_sha = hashlib.sha256(DEFAULT_SOURCE.read_bytes()).hexdigest()
    summary = load(DEFAULT_SOURCE, path / "ai_share.db", path / "dq_report.json")
    conn = db.connect(path / "ai_share.db")
    yield conn, summary, source_sha, path
    conn.close()


def rows(loaded, sql: str) -> list[tuple]:
    return [tuple(row) for row in loaded[0].execute(sql)]


def test_record_counts(loaded):
    _, summary, source_sha, _ = loaded
    assert summary["rows"] == {
        "actors": 10,
        "projects": 4,
        "releases": 6,
        "merge_requests": 260,
        "mr_changes": 618,
    }
    assert summary["source_sha256"] == source_sha


def test_source_is_not_modified(loaded):
    assert hashlib.sha256(DEFAULT_SOURCE.read_bytes()).hexdigest() == loaded[2]


def test_real_data_has_no_warnings_and_no_service_actor(loaded):
    assert loaded[1]["warnings"] == []
    assert rows(loaded, "SELECT COUNT(*) FROM actors WHERE actor_id = 0") == [(0,)]


def test_second_load_changes_nothing(loaded):
    path = loaded[3]
    again = load(DEFAULT_SOURCE, path / "ai_share.db", path / "dq_report.json")
    assert again["changed_rows"] == 0


@pytest.mark.parametrize("view", ["v_mr_lines", "v_file_changes"])
def test_merged_lines_by_type(loaded, view):
    sql = f"SELECT actor_type, SUM(changed_lines) FROM {view} WHERE state = 'merged' GROUP BY 1"
    assert dict(rows(loaded, sql)) == {"ai_agent": 49245, "human": 20452, "unknown": 1045}


def test_control_measures(loaded):
    added_and_count = rows(
        loaded,
        "SELECT actor_type, SUM(added_lines), COUNT(*) FROM v_mr_lines"
        " WHERE state = 'merged' GROUP BY 1 ORDER BY 1",
    )
    assert added_and_count == [
        ("ai_agent", 32254, 90),
        ("human", 12978, 34),
        ("unknown", 604, 2),
    ]
    assert rows(loaded, "SELECT SUM(changed_lines) FROM v_mr_lines") == [(143696,)]


def test_releases(loaded):
    sql = (
        "SELECT COALESCE(release_tag, 'unreleased'), COUNT(*), SUM(changed_lines)"
        " FROM v_mr_lines WHERE state = 'merged' GROUP BY release_tag"
    )
    assert sorted(rows(loaded, sql)) == [
        ("unreleased", 13, 6341),
        ("v1.1.0", 15, 8529),
        ("v1.2.0", 12, 6316),
        ("v1.3.0", 23, 12844),
        ("v1.4.0", 22, 12672),
        ("v1.5.0", 26, 14089),
        ("v1.6.0", 15, 9951),
    ]


def test_trace_example(loaded):
    sql = (
        "SELECT file_path, added_lines, removed_lines, changed_lines"
        " FROM v_file_changes WHERE mr_iid = 1 ORDER BY file_path"
    )
    assert rows(loaded, sql) == [
        ("api/migrations/013.sql", 40, 7, 47),
        ("api/schema.py", 171, 89, 260),
    ]


def test_unknown_mrs(loaded):
    sql = "SELECT mr_iid FROM v_mr_lines WHERE actor_type = 'unknown' AND state = 'merged'"
    assert sorted(rows(loaded, sql)) == [(6,), (24,)]


def test_foreign_keys(loaded):
    assert rows(loaded, "PRAGMA foreign_key_check") == []


def test_fr4_record_counts(loaded):
    _, summary, _, _ = loaded
    assert summary["fr4_rows"] == {
        "discussions": 988,
        "discussion_notes": 2510,
        "pipeline_results": 241,
    }
    assert rows(loaded, "SELECT COUNT(*) FROM v_mr_facts") == [(260,)]
    assert rows(loaded, "SELECT COUNT(*) FROM v_thread_facts") == [(988,)]
    assert rows(loaded, "SELECT COUNT(*) FROM v_pipeline_facts") == [(260,)]


def test_fr4_threads_and_pipelines(loaded):
    assert rows(
        loaded,
        "SELECT SUM(eligible), SUM(eligible AND NOT resolved), SUM(is_self_resolved)"
        " FROM v_thread_facts",
    ) == [(962, 433, 135)]
    assert rows(
        loaded,
        "SELECT COUNT(*), SUM(has_pipeline), SUM(status = 'missing') FROM v_pipeline_facts",
    ) == [(260, 241, 19)]
