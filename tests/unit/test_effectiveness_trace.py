import json
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone

import pytest

from core.effectiveness import (
    EFFECTIVENESS_METRICS,
    compute_effectiveness,
    explain_effectiveness,
)
from core.effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)

START = datetime(2026, 3, 5, tzinfo=UTC)
END = START + timedelta(days=1)


@pytest.fixture
def snapshot():
    mrs = [
        EffectivenessMR(10, 1, "merged", START.astimezone(timezone(timedelta(hours=3))),
                        1, "ai_agent", "Backend", "v1"),
        EffectivenessMR(20, 1, "closed", START, actor_type="human", role="QA"),
        EffectivenessMR(10, 2, "opened", START, 2, "human"),
        EffectivenessMR(30, 1, "opened", START, 3, "ai_agent", "QA"),
        EffectivenessMR(10, 3, "merged", END, 1, "ai_agent", "Backend"),
    ]
    self_note = DiscussionNote(False, True, True, 1, note_id=101)
    other_note = DiscussionNote(False, True, True, 2, note_id=102)
    system = DiscussionNote(True, True, False, note_id=103)
    unresolved = DiscussionNote(False, True, False, note_id=104)
    unresolved_author = DiscussionNote(False, True, True, note_id=105)
    discussions = [
        DiscussionThread(mrs[0].key, "self", (self_note, system)),
        DiscussionThread(mrs[1].key, "other", (other_note,)),
        DiscussionThread(mrs[1].key, "unknown", (other_note, unresolved_author)),
        DiscussionThread(mrs[0].key, "ambiguous", (self_note, other_note)),
        DiscussionThread(mrs[0].key, "individual", (self_note,), individual_note=True),
        DiscussionThread(mrs[2].key, "empty", ()),
        DiscussionThread(mrs[2].key, "nonresolvable", (DiscussionNote(False, False, True),)),
        DiscussionThread(mrs[0].key, "partial", (self_note, unresolved)),
        DiscussionThread(mrs[4].key, "outside", (self_note,)),
    ]
    pipelines = [
        PipelineResult(mrs[0].key, "success", "failed", "not_configured", run_seq=1),
        PipelineResult(mrs[2].key, "running", "success", "failed", run_seq=2),
        PipelineResult(mrs[3].key, "failed", "not_configured", "success"),
        PipelineResult(mrs[4].key, "success", "success", "success", run_seq=1),
    ]
    return mrs, discussions, pipelines


def _sum_rows(rows, target):
    observed = Counter()
    for row in rows:
        assert row["coverage"].keys() == target["coverage"].keys()
        observed.update(row["coverage"])
    assert sum(row["numerator_contribution"] for row in rows) == target["numerator"]
    assert sum(row["denominator_contribution"] for row in rows) == target["denominator"]
    assert {key: observed[key] for key in target["coverage"]} == target["coverage"]


@pytest.mark.parametrize("group_by", [None, "author", "actor_type", "role", "project"])
@pytest.mark.parametrize("metric", EFFECTIVENESS_METRICS)
def test_trace_reconciles_every_metric_and_group(snapshot, metric, group_by):
    mrs, discussions, pipelines = snapshot
    scope = EffectivenessScope(created_from=START, created_to=END)
    trace = explain_effectiveness(
        iter(mrs), metric=metric, discussions=iter(discussions), pipelines=iter(pipelines),
        group_by=group_by, scope=scope,
    )
    report = compute_effectiveness(mrs, discussions=discussions, pipelines=pipelines, scope=scope, group_by=group_by)
    assert trace["metric"] == metric
    assert trace["group_by"] == group_by
    assert trace["totals"] == {"mr_count": 4, **report["totals"]["metrics"][metric]}
    assert trace["groups"] == [
        {"key": group["key"], "mr_count": group["mr_count"], **group["metrics"][metric]}
        for group in report["groups"]
    ]
    rows = trace["rows"]
    assert len(rows) == (8 if metric in ("E4", "E5") else 4)
    assert all((row["project_id"], row["iid"]) != (10, 3) for row in rows)
    _sum_rows(rows, trace["totals"])
    for group in trace["groups"]:
        _sum_rows([row for row in rows if row["group_key"] == group["key"]], group)
    if group_by is None:
        assert all(row["group_key"] is None for row in rows)
    assert json.loads(json.dumps(trace, allow_nan=False)) == trace


@pytest.mark.parametrize("metric", EFFECTIVENESS_METRICS)
def test_empty_trace_keeps_zero_coverage(metric, snapshot):
    mrs, discussions, pipelines = snapshot
    trace = explain_effectiveness(
        mrs, metric=metric, discussions=discussions, pipelines=pipelines,
        scope=EffectivenessScope(project_ids=()), group_by="author",
    )
    assert trace["groups"] == trace["rows"] == []
    assert trace["totals"]["mr_count"] == trace["totals"]["numerator"] == trace["totals"]["denominator"] == 0
    assert trace["totals"]["value"] is None
    assert set(trace["totals"]["coverage"].values()) == {0}


@pytest.mark.parametrize(("metric", "numerators"), [
    ("E1", [1, 0, 0, 0]), ("E2", [1, 0, 0, 0]), ("E3", [0, 1, 0, 0]),
])
def test_mr_rows_carry_status_release_and_normalized_author(snapshot, metric, numerators):
    mrs, _, _ = snapshot
    rows = explain_effectiveness(mrs[:4], metric=metric, group_by="author")["rows"]
    assert [row["numerator_contribution"] for row in rows] == numerators
    assert [row["denominator_contribution"] for row in rows] == [1, 1, 1, 1]
    assert [row["release_tag"] for row in rows] == ["v1", None, None, None]
    assert [row["group_key"] for row in rows] == [1, None, 2, 3]
    assert rows[0]["kind"] == "mr" and rows[0]["status"] == "merged"
    assert rows[0]["created_at"] == "2026-03-05T00:00:00+00:00"
    assert (rows[1]["author_id"], rows[1]["actor_type"], rows[1]["role"], rows[1]["status"]) == (
        None, "unknown", None, "closed",
    )


def test_thread_trace_keeps_notes_and_explains_every_classification(snapshot):
    mrs, discussions, _ = snapshot
    scope = EffectivenessScope(created_to=END)
    e4 = explain_effectiveness(mrs, metric="E4", discussions=discussions, scope=scope)
    e5 = explain_effectiveness(mrs, metric="E5", discussions=discussions, scope=scope)
    rows = {row["discussion_id"]: row for row in e5["rows"]}
    assert {
        key: (row["status"], row["resolver_status"], row["resolved_by"], row["exclusion_reason"])
        for key, row in rows.items()
    } == {
        "self": ("resolved", "self", 1, None),
        "other": ("resolved", "other", 2, None),
        "unknown": ("resolved", "unknown", None, None),
        "ambiguous": ("resolved", "ambiguous", None, None),
        "individual": ("excluded", None, None, "individual_note"),
        "empty": ("excluded", None, None, "no_notes"),
        "nonresolvable": ("excluded", None, None, "no_resolvable_notes"),
        "partial": ("unresolved", None, None, None),
    }
    assert rows["self"]["kind"] == "thread"
    assert rows["self"]["notes"] == [
        {"note_id": 101, "system": False, "resolvable": True, "resolved": True, "resolved_by": 1},
        {"note_id": 103, "system": True, "resolvable": True, "resolved": False, "resolved_by": None},
    ]
    assert rows["empty"]["notes"] == []
    assert rows["individual"]["individual_note"] is True
    assert rows["other"]["author_id"] is None
    assert rows["ambiguous"]["coverage"] == {"self": 0, "other": 0, "unknown": 1}
    assert rows["partial"]["denominator_contribution"] == 0
    assert rows["self"]["numerator_contribution"] == 1
    assert e4["totals"]["coverage"] == {"excluded": 3, "resolved": 4, "unresolved": 1}
    assert e4["totals"]["numerator"] == 1
    assert e5["totals"]["coverage"] == {"self": 1, "other": 1, "unknown": 2}


@pytest.mark.parametrize(("metric", "check", "statuses", "numerator", "denominator"), [
    ("E6", "lint", ["success", "missing", "missing", "failed"], 1, 2),
    ("E7", "tests", ["failed", "missing", "success", "not_configured"], 1, 2),
    ("E8", "sast", ["not_configured", "missing", "failed", "success"], 1, 2),
])
def test_check_rows_distinguish_missing_pipeline_from_missing_check(
    snapshot, metric, check, statuses, numerator, denominator,
):
    mrs, _, pipelines = snapshot
    result = explain_effectiveness(mrs, metric=metric, pipelines=pipelines, scope=EffectivenessScope(created_to=END))
    rows = result["rows"]
    assert [(row["kind"], row["check"]) for row in rows] == [("check", check)] * 4
    assert [row["status"] for row in rows] == statuses
    assert [row["has_pipeline"] for row in rows] == [True, False, True, True]
    assert [row["run_seq"] for row in rows] == [1, None, 2, None]
    assert rows[1]["denominator_contribution"] == rows[1]["numerator_contribution"] == 0
    assert rows[1]["coverage"]["missing"] == 1
    assert (result["totals"]["numerator"], result["totals"]["denominator"]) == (numerator, denominator)


def test_trace_rejects_bad_metric_and_invalid_rows_outside_slice(snapshot):
    mrs, discussions, _ = snapshot
    with pytest.raises(ValueError, match="Unknown effectiveness metric"):
        explain_effectiveness(mrs, metric="M1")
    with pytest.raises(ValueError, match="Unknown grouping"):
        explain_effectiveness(mrs, metric="E1", group_by="release")
    with pytest.raises(ValueError, match="Duplicate discussion ID"):
        explain_effectiveness(
            mrs, metric="E1", discussions=[discussions[-1], discussions[-1]],
            scope=EffectivenessScope(created_to=END),
        )


@pytest.mark.parametrize("note_id", [False, "1"])
def test_note_id_requires_an_integer(note_id):
    with pytest.raises(ValueError, match="note_id"):
        DiscussionNote(False, True, True, note_id=note_id)


@pytest.mark.parametrize("run_seq", [0, True, "1"])
def test_run_seq_requires_a_positive_integer(run_seq):
    with pytest.raises(ValueError, match="run_seq"):
        PipelineResult((10, 1), run_seq=run_seq)
