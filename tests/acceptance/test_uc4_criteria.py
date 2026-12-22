"""Критерии приёмки UC-4, проверенные сквозь ETL и ядро."""

import json
from pathlib import Path

import pytest

from core.metrics import compute_share
from core.reports import build_release_report, build_trend
from core.scopes import ScopeParams
from core.trace import explain
from etl import db
from etl.classify import reclassify, reset_classification
from tests.support.pipeline import read_models, run_pipeline

MINI = Path(__file__).resolve().parents[1] / "fixtures" / "mini.json"
CATEGORIES = ("ai_agent", "human", "unknown")


@pytest.fixture
def data():
    return json.loads(MINI.read_text(encoding="utf-8"))


@pytest.fixture
def models(data, tmp_path):
    return run_pipeline(data, tmp_path)


def amounts(mrs, **kwargs):
    categories = compute_share(mrs, **kwargs)["totals"]["categories"]
    return {k: v["measure_value"] for k, v in categories.items()}


@pytest.mark.parametrize("group_by", ["release", "project", "author", "role", "file", "extension"])
@pytest.mark.parametrize("metric", ["M1", "M2"])
def test_shares_sum_to_100_and_groups_partition_total(models, metric, group_by):
    mrs, changes, _ = models
    report = compute_share(mrs, metric=metric, group_by=group_by, file_changes=changes)
    for block in [report["totals"], *report["groups"]]:
        if block["measure_value"]:
            assert sum(c["share"] for c in block["categories"].values()) == pytest.approx(100)
    assert sum(g["measure_value"] for g in report["groups"]) == report["totals"]["measure_value"]


@pytest.mark.parametrize("category", CATEGORIES)
def test_percentage_can_be_traced_to_source_diffs(data, models, category):
    """Сверяем строки трассировки с исходным JSON, а не только с итогом самой системы."""
    mrs, changes, _ = models
    trace = explain(mrs, file_changes=changes, actor_type=category)
    source = {(d["mr_iid"], d["file_path"]): d["added_lines"] + d["removed_lines"]
              for d in data["diffs"]}
    keys = [(r["iid"], r["file_path"]) for r in trace["rows"]]
    assert len(keys) == len(set(keys))
    assert all(r["contribution"] == source[(r["iid"], r["file_path"])] for r in trace["rows"])
    assert sum(r["contribution"] for r in trace["rows"]) == trace["numerator"]
    assert trace["numerator"] == amounts(mrs)[category]


def test_unmarked_bot_like_user_is_unknown(models):
    mrs, _, _ = models
    assert {m.actor_category for m in mrs if m.author_id == 5} == {"unknown"}


@pytest.mark.parametrize("raw", [None, "", "  ", "bot", "ai-agent", 1, True])
def test_bad_marking_never_becomes_ai_or_human(data, tmp_path, raw):
    for user in data["users"]:
        user["actor_type"] = raw
    mrs, _, _ = run_pipeline(data, tmp_path)
    result = amounts(mrs)
    assert result["ai_agent"] == result["human"] == 0
    assert result["unknown"] == 1000


def test_input_order_does_not_change_report(data, models, tmp_path):
    reordered = {k: list(reversed(v)) if isinstance(v, list) else v for k, v in data.items()}
    mrs, changes, releases = run_pipeline(reordered, tmp_path, "reordered.db")
    for group_by in ("release", "author", "file"):
        assert compute_share(mrs, group_by=group_by, file_changes=changes) == compute_share(
            models[0], group_by=group_by, file_changes=models[1])
    assert build_trend(mrs, releases) == build_trend(models[0], models[2])


def test_repeated_collection_keeps_values(data, models, tmp_path):
    mrs, changes, _ = run_pipeline(data, tmp_path)
    assert compute_share(mrs, group_by="file", file_changes=changes) == compute_share(
        models[0], group_by="file", file_changes=models[1])


def test_reclassification_moves_lines_and_reset_restores_them(models, tmp_path):
    path = tmp_path / "uc4.db"
    before = amounts(models[0])
    conn = db.connect(path)
    try:
        reclassify(conn, "ci-bot", "ai_agent", "подтверждено куратором")
        after = amounts(read_models(path)[0])
        assert after == {"ai_agent": before["ai_agent"] + 50, "human": before["human"],
                         "unknown": before["unknown"] - 50}
        reset_classification(conn, "ci-bot", "отмена")
        assert amounts(read_models(path)[0]) == before
        log = conn.execute("SELECT old_type, new_type FROM actor_classification_log"
                           " ORDER BY log_id").fetchall()
        assert [tuple(r) for r in log] == [("unknown", "ai_agent"), ("ai_agent", "unknown")]
    finally:
        conn.close()


def test_empty_selection_is_no_data_not_crash(models):
    mrs, changes, _ = models
    report = build_release_report(mrs, release_tag="v9.9.9", file_changes=changes)
    assert report["merge_requests"] == []
    assert report["totals"]["measure_value"] == 0
    assert all(c["share"] is None for c in report["totals"]["categories"].values())


@pytest.mark.xfail(strict=True, reason=(
    "Бизнес-правило о вложенных проектах: нужна агрегация вложенных проектов на родительском уровне, "
    "а фильтр group_paths сравнивает путь только на точное совпадение"))
def test_parent_group_includes_nested_projects(models):
    mrs, _, _ = models
    scope = ScopeParams(group_paths=("demo",))
    assert compute_share(mrs, scope=scope)["totals"]["measure_value"] == 1000
