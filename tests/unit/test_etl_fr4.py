"""Тесты FR-4 / UC-3 (контракт 1.1.0): треды, комментарии, проверки, DQ и VIEW."""

import copy
import json
from pathlib import Path

import pytest

from etl import db
from etl.classify import reclassify
from etl.config import DEFAULT_SOURCE
from etl.dq_checks import check_source
from etl.load import DataQualityError, load

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "mini_fr4.json"


def raw_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def check(data: dict) -> dict:
    return check_source(json.dumps(data, ensure_ascii=False).encode(), "mini_fr4.json")[1]


def failed_ids(report: dict) -> set[str]:
    return {c["id"] for c in report["checks"] if c["status"] == "failed"}


def warning_ids(report: dict) -> set[str]:
    return {c["id"] for c in report["checks"] if c["status"] == "warning"}


@pytest.fixture
def fr4_source(tmp_path) -> Path:
    path = tmp_path / "mini_fr4.json"
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


@pytest.fixture
def loaded(fr4_source, tmp_path):
    db_path = tmp_path / "fr4.db"
    summary = load(fr4_source, db_path, tmp_path / "dq.json")
    conn = db.connect(db_path)
    yield conn, summary, db_path
    conn.close()


def rows(conn, sql: str, *params) -> list[tuple]:
    return [tuple(row) for row in conn.execute(sql, params)]


# ---------------------------------------------------------------------------
# DQ-проверки
# ---------------------------------------------------------------------------


def test_mini_fr4_passes_with_expected_warnings():
    report = check(raw_fixture())
    assert report["status"] == "passed"
    assert report["error_count"] == 0
    # Ненавязчивые наблюдения не блокируют загрузку, но видны в отчёте.
    assert warning_ids(report) == {
        "discussion_has_notes",
        "resolved_by_exists",
        "thread_resolver_ambiguous",
    }
    assert report["warning_count"] == 3
    assert report["records"]["discussions"] == 9
    assert report["records"]["pipelines"] == 5
    assert report["info"]["eligible_threads"] == 6
    assert report["info"]["resolved_threads"] == 4
    assert report["info"]["unresolved_threads"] == 2
    assert report["info"]["unknown_resolver_threads"] == 1
    assert report["info"]["ambiguous_resolver_threads"] == 1
    assert report["info"]["mrs_without_pipeline"] == 1
    assert report["info"]["mrs_with_multiple_pipelines"] == 1


def test_uc4_dataset_without_fr4_sections_still_valid(mini):
    report = check(mini)
    assert report["status"] == "passed"
    assert report["records"]["discussions"] == 0
    assert report["records"]["pipelines"] == 0
    assert report["warning_count"] == 0


def _dup_discussion(d):
    d["discussions"].append(copy.deepcopy(d["discussions"][0]))


def _dup_note(d):
    d["discussions"][1]["notes"].append(copy.deepcopy(d["discussions"][0]["notes"][0]))


def _disc_unknown_mr(d):
    d["discussions"][0]["mr_iid"] = 999


def _pipe_unknown_mr(d):
    d["pipelines"][0]["mr_iid"] = 999


def _bad_pipeline_status(d):
    d["pipelines"][0]["status"] = "broken"


def _bad_check_status(d):
    d["pipelines"][0]["lint_status"] = "ok"


def _no_notes(d):
    d["discussions"][0]["notes"] = []


def _unknown_note_author(d):
    d["discussions"][0]["notes"][0]["author"] = {"id": 77, "username": "ghost"}


def _resolved_without_resolver(d):
    d["discussions"][0]["notes"][0]["resolved_by"] = None


def _resolved_false_with_resolver(d):
    d["discussions"][2]["notes"][0]["resolved_by"] = {"id": 1, "username": "alice"}


def _system_resolvable(d):
    note = d["discussions"][4]["notes"][0]
    note["resolvable"] = True


ERROR_BREAKERS = {
    "discussion_id_unique": _dup_discussion,
    "note_id_unique": _dup_note,
    "discussion_mr_exists": _disc_unknown_mr,
    "pipeline_mr_exists": _pipe_unknown_mr,
    "pipeline_status_valid": _bad_pipeline_status,
    "check_status_valid": _bad_check_status,
}

WARNING_BREAKERS = {
    "discussion_has_notes": _no_notes,
    "note_author_exists": _unknown_note_author,
    "resolved_by_consistency": _resolved_without_resolver,
    "thread_resolver_ambiguous": None,
}


@pytest.mark.parametrize("check_id", ERROR_BREAKERS)
def test_structural_violation_fails_and_blocks_load(check_id, fr4_source, tmp_path):
    data = raw_fixture()
    ERROR_BREAKERS[check_id](data)
    report = check(data)
    assert report["status"] == "failed"
    assert check_id in failed_ids(report)
    fr4_source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DataQualityError):
        load(fr4_source, tmp_path / "blocked.db", tmp_path / "dq.json")
    assert not (tmp_path / "blocked.db").exists()


@pytest.mark.parametrize(
    ("check_id", "mutate"),
    [
        ("discussion_has_notes", _no_notes),
        ("note_author_exists", _unknown_note_author),
        ("resolved_by_consistency", _resolved_without_resolver),
        ("resolved_by_consistency", _resolved_false_with_resolver),
        ("resolved_by_consistency", _system_resolvable),
    ],
)
def test_ambiguous_data_is_warning_and_does_not_block(check_id, mutate, fr4_source, tmp_path):
    data = raw_fixture()
    mutate(data)
    report = check(data)
    assert report["status"] == "passed"
    assert report["error_count"] == 0
    assert check_id in warning_ids(report)
    fr4_source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    summary = load(fr4_source, tmp_path / "ok.db", tmp_path / "dq.json")
    assert summary["rows"]["merge_requests"] == 5


def test_schema_rejects_bad_fr4_types():
    data = raw_fixture()
    data["discussions"][0]["notes"][0]["id"] = "1"
    assert failed_ids(check(data)) == {"schema_valid"}
    data = raw_fixture()
    data["pipelines"][0]["status"] = 1
    assert failed_ids(check(data)) == {"schema_valid"}


# ---------------------------------------------------------------------------
# Загрузка и идемпотентность
# ---------------------------------------------------------------------------


def test_load_counts_and_summary(loaded):
    conn, summary, _ = loaded
    # Формат сводки UC-4 не изменился.
    assert summary["rows"] == {
        "actors": 4,
        "projects": 2,
        "releases": 2,
        "merge_requests": 5,
        "mr_changes": 5,
    }
    assert summary["fr4_rows"] == {
        "discussions": 9,
        "discussion_notes": 10,
        "pipeline_results": 5,
    }
    assert rows(conn, "PRAGMA foreign_key_check") == []


def test_second_load_changes_nothing_and_reload_is_stable(loaded, fr4_source, tmp_path):
    conn, summary, db_path = loaded
    before = rows(conn, "SELECT * FROM discussion_notes ORDER BY note_id")
    again = load(fr4_source, db_path, tmp_path / "dq.json")
    assert again["changed_rows"] == 0
    assert rows(conn, "SELECT * FROM discussion_notes ORDER BY note_id") == before
    reloaded = load(fr4_source, db_path, tmp_path / "dq.json", reload=True)
    assert reloaded["fr4_rows"] == summary["fr4_rows"]
    assert rows(conn, "SELECT * FROM discussion_notes ORDER BY note_id") == before


def test_new_snapshot_removes_stale_fr4_rows(loaded, fr4_source, tmp_path):
    conn, _, db_path = loaded
    data = raw_fixture()
    data["discussions"] = [d for d in data["discussions"] if d["id"] != "disc-2"]
    # в disc-1 убираем комментарий
    data["discussions"][0]["notes"] = []
    data["pipelines"] = [p for p in data["pipelines"] if p["mr_iid"] != 5]
    fr4_source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    summary = load(fr4_source, db_path, tmp_path / "dq.json")
    assert summary["fr4_rows"]["discussions"] == 8
    assert summary["fr4_rows"]["discussion_notes"] == 8
    assert summary["fr4_rows"]["pipeline_results"] == 4
    assert any("discussions=" in w for w in summary["warnings"])
    assert rows(conn, "SELECT discussion_id FROM discussions ORDER BY 1") == [
        (x,) for x in ["disc-1", "disc-3", "disc-4", "disc-5", "disc-6", "disc-7", "disc-8", "disc-9"]
    ]


def test_manual_reclassification_survives_and_is_visible_in_views(loaded, fr4_source, tmp_path):
    conn, _, db_path = loaded
    before = rows(conn, "SELECT actor_type FROM v_mr_facts WHERE author_id = 4")
    assert before == [("unknown",)]
    assert reclassify(conn, "ci-bot", "ai_agent", "Подтверждено")
    assert rows(conn, "SELECT DISTINCT actor_type FROM v_mr_facts WHERE author_id = 4") == [
        ("ai_agent",)
    ]
    load(fr4_source, db_path, tmp_path / "dq.json", reload=True)
    assert rows(conn, "SELECT actor_type, is_manual FROM actors WHERE actor_id = 4") == [
        ("ai_agent", 1)
    ]


# ---------------------------------------------------------------------------
# Представления
# ---------------------------------------------------------------------------


def test_v_mr_facts_one_row_per_mr(loaded):
    conn, _, _ = loaded
    assert rows(
        conn,
        "SELECT mr_iid, actor_type, role, state, release_tag FROM v_mr_facts ORDER BY mr_iid",
    ) == [
        (1, "ai_agent", "Backend", "merged", "v1.1.0"),
        (2, "human", "Developer", "merged", None),
        (3, "ai_agent", "Backend", "closed", None),
        (4, "human", "Developer", "opened", None),
        (5, "unknown", None, "merged", "v1.1.0"),
    ]


def test_v_thread_facts_classification(loaded):
    conn, _, _ = loaded
    assert rows(
        conn,
        """
        SELECT discussion_id, eligible, exclusion_reason, resolved, resolver_state,
               resolved_by_id, resolved_by_actor_type, resolved_by_known,
               is_self_resolved, is_external_resolved,
               is_unknown_resolver, is_ambiguous_resolver
        FROM v_thread_facts ORDER BY discussion_id
        """,
    ) == [
        ("disc-1", 1, None, 1, "resolved", 2, "ai_agent", 1, 1, 0, 0, 0),
        ("disc-2", 1, None, 1, "resolved", 1, "human", 1, 0, 1, 0, 0),
        ("disc-3", 1, None, 0, "unresolved", None, None, 0, 0, 0, 0, 0),
        ("disc-4", 0, "individual_note", 0, "not_eligible", None, None, 0, 0, 0, 0, 0),
        ("disc-5", 0, "no_resolvable_notes", 0, "not_eligible", None, None, 0, 0, 0, 0, 0),
        ("disc-6", 1, None, 1, "unknown_resolver", None, None, 0, 0, 0, 1, 0),
        ("disc-7", 1, None, 1, "ambiguous_resolver", None, None, 0, 0, 0, 0, 1),
        ("disc-8", 0, "no_notes", 0, "not_eligible", None, None, 0, 0, 0, 0, 0),
        ("disc-9", 1, None, 0, "unresolved", None, None, 0, 0, 0, 0, 0),
    ]


def test_v_thread_facts_no_fanout(loaded):
    conn, _, _ = loaded
    assert rows(conn, "SELECT COUNT(*) FROM v_thread_facts") == [(9,)]
    assert rows(
        conn,
        "SELECT SUM(notes_count), SUM(resolvable_notes_count), SUM(resolved_notes_count)"
        " FROM v_thread_facts",
    ) == [(10, 9, 7)]


def test_v_pipeline_facts_latest_and_missing(loaded):
    conn, _, _ = loaded
    assert rows(
        conn,
        """
        SELECT mr_iid, pipeline_id, run_seq, runs_count, has_pipeline,
               status, lint_status, test_status, sast_status
        FROM v_pipeline_facts ORDER BY mr_iid
        """,
    ) == [
        (1, "pipeline:1:1", 1, 1, 1, "success", "success", "success", "success"),
        (2, "pipeline:2:1", 1, 1, 1, "failed", "failed", "not_configured", "not_configured"),
        (3, "pipeline:3:2", 2, 2, 1, "failed", "success", "failed", "not_configured"),
        (4, None, None, 0, 0, "missing", "missing", "missing", "missing"),
        (5, "pipeline:5:1", 1, 1, 1, "success", "not_configured", "success", "not_configured"),
    ]
    # История запусков сохранена в таблице, последний отмечен is_latest.
    assert rows(
        conn, "SELECT pipeline_id, is_latest FROM pipeline_results WHERE mr_id = 5003 ORDER BY run_seq"
    ) == [("pipeline:3:1", 0), ("pipeline:3:2", 1)]


def test_missing_pipeline_is_not_counted_as_failed(loaded):
    conn, _, _ = loaded
    assert rows(
        conn,
        "SELECT COUNT(*) FROM v_pipeline_facts"
        " WHERE has_pipeline = 1 AND status = 'failed'",
    ) == [(2,)]
    assert rows(
        conn,
        "SELECT COUNT(*) FROM v_pipeline_facts"
        " WHERE lint_status = 'failed' OR test_status = 'failed' OR sast_status = 'failed'",
    ) == [(2,)]


def test_real_dataset_fr4_views():
    """Сверка с предварительными эталонами индивидуального ТЗ (раздел 2.4)."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "real.db"
        summary = load(DEFAULT_SOURCE, db_path, Path(tmp) / "dq.json")
        assert summary["rows"] == {
            "actors": 10,
            "projects": 4,
            "releases": 6,
            "merge_requests": 260,
            "mr_changes": 618,
        }
        assert summary["fr4_rows"] == {
            "discussions": 988,
            "discussion_notes": 2510,
            "pipeline_results": 241,
        }
        conn = db.connect(db_path)
        try:
            assert rows(conn, "SELECT COUNT(*) FROM v_mr_facts") == [(260,)]
            assert rows(conn, "SELECT COUNT(*) FROM v_thread_facts") == [(988,)]
            assert rows(conn, "SELECT COUNT(*) FROM v_pipeline_facts") == [(260,)]
            assert rows(
                conn,
                "SELECT eligible, COUNT(*) FROM v_thread_facts GROUP BY 1 ORDER BY 1",
            ) == [(0, 26), (1, 962)]
            assert rows(
                conn,
                """
                SELECT mr_author_actor_type, SUM(eligible), SUM(resolved), SUM(is_self_resolved)
                FROM v_thread_facts GROUP BY 1 ORDER BY 1
                """,
            ) == [("ai_agent", 629, 328, 64), ("human", 296, 180, 68), ("unknown", 37, 21, 3)]
            assert rows(
                conn,
                """
                SELECT mr_author_actor_type, COUNT(*), SUM(has_pipeline)
                FROM v_pipeline_facts GROUP BY 1 ORDER BY 1
                """,
            ) == [("ai_agent", 177, 165), ("human", 74, 68), ("unknown", 9, 8)]
            assert rows(
                conn,
                """
                SELECT mr_author_actor_type,
                       SUM(lint_status = 'success'), SUM(lint_status = 'failed'),
                       SUM(lint_status = 'not_configured'),
                       SUM(test_status = 'success'), SUM(test_status = 'failed'),
                       SUM(test_status = 'not_configured'),
                       SUM(sast_status = 'success'), SUM(sast_status = 'failed'),
                       SUM(sast_status = 'not_configured')
                FROM v_pipeline_facts GROUP BY 1 ORDER BY 1
                """,
            ) == [
                ("ai_agent", 80, 22, 63, 78, 35, 52, 62, 0, 103),
                ("human", 39, 7, 22, 34, 21, 13, 24, 0, 44),
                ("unknown", 5, 1, 2, 4, 2, 2, 5, 0, 3),
            ]
        finally:
            conn.close()
