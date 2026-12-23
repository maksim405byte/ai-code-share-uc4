import json
from datetime import datetime, timedelta, timezone

import pytest

from core.effectiveness import compute_effectiveness
from core.effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)


START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = START + timedelta(days=1)


def test_counts_all_mr_states_and_only_real_releases():
    mrs = [
        EffectivenessMR(1, 1, "opened", START),
        EffectivenessMR(1, 2, "closed", START),
        EffectivenessMR(1, 3, "merged", START),
        EffectivenessMR(2, 1, "merged", START, release_tag="v1"),
    ]

    report = compute_effectiveness(iter(mrs))
    assert json.loads(json.dumps(report)) == report
    assert report["totals"]["mr_count"] == 4
    metrics = report["totals"]["metrics"]
    coverage = {"opened": 1, "closed": 1, "merged": 2}
    assert metrics["E1"] == {
        "numerator": 2, "denominator": 4, "value": 0.5, "coverage": coverage,
    }
    assert metrics["E2"] == {
        "numerator": 1, "denominator": 4, "value": 0.25, "coverage": {**coverage, "released": 1},
    }
    assert metrics["E3"] == {
        "numerator": 1, "denominator": 4, "value": 0.25, "coverage": coverage,
    }


def test_scope_uses_created_at_in_utc_and_combines_filters():
    east = timezone(timedelta(hours=3))
    west = timezone(timedelta(hours=-5))
    mrs = [
        EffectivenessMR(1, 1, "opened", START.astimezone(east), 5, "ai_agent", "QA"),
        EffectivenessMR(2, 1, "closed", START, 6, "ai_agent", "Backend"),
        EffectivenessMR(2, 2, "merged", END.astimezone(west), 6, "ai_agent", "QA"),
        EffectivenessMR(1, 2, "merged", START - timedelta(microseconds=1), 5, "ai_agent", "QA"),
        EffectivenessMR(1, 3, "closed", START, 7, "human", "QA"),
        EffectivenessMR(1, 4, "closed", START, 8, "ai_agent", "QA"),
        EffectivenessMR(3, 1, "closed", START, 5, "ai_agent", "QA"),
    ]
    scope = EffectivenessScope(
        created_from=START.astimezone(west), created_to=END.astimezone(east),
        project_ids=(1, 2), author_ids=(5, 6), actor_types=("ai_agent",), roles=("QA",),
    )
    report = compute_effectiveness(mrs, scope=scope, group_by="author")
    assert mrs[0].created_at.tzinfo is timezone.utc
    assert scope.created_from.tzinfo is timezone.utc
    assert scope.created_to.tzinfo is timezone.utc
    assert report["totals"]["mr_count"] == 1
    assert [group["key"] for group in report["groups"]] == [5]
    assert report["totals"]["metrics"]["E1"]["value"] == 0
    assert compute_effectiveness(
        mrs, scope=EffectivenessScope(created_from=END)
    )["totals"]["mr_count"] == 1


@pytest.mark.parametrize("records, scope", [
    ([], EffectivenessScope()),
    ([EffectivenessMR(1, 1, "opened", START)], EffectivenessScope(project_ids=())),
    ([EffectivenessMR(1, 1, "opened", START)], EffectivenessScope(created_from=START, created_to=START)),
])
def test_empty_slice_has_zero_counts_and_null_values(records, scope):
    report = compute_effectiveness(records, scope=scope, group_by="actor_type")
    assert report["groups"] == []
    assert report["totals"]["mr_count"] == 0
    assert set(report["totals"]["metrics"]) == {f"E{i}" for i in range(1, 9)}
    for metric in report["totals"]["metrics"].values():
        assert metric["numerator"] == metric["denominator"] == 0
        assert metric["value"] is None
        assert metric["coverage"] and set(metric["coverage"].values()) == {0}


def test_threads_are_counted_once_and_ambiguity_is_visible():
    mr = EffectivenessMR(1, 1, "opened", START, author_id=5)
    opened = DiscussionNote(False, True, False)
    self_resolved = DiscussionNote(False, True, True, 5)
    other_resolved = DiscussionNote(False, True, True, 8)
    missing_resolver = DiscussionNote(False, True, True)
    system = DiscussionNote(True, True, False)
    unresolvable = DiscussionNote(False, False, False)
    notes_by_thread = {
        "empty": (),
        "excluded": (system, unresolvable),
        "opened": (opened, opened, opened),
        "mixed_state": (self_resolved, opened),
        "self": (self_resolved, system, self_resolved, unresolvable),
        "other": (other_resolved,),
        "conflicting_resolvers": (self_resolved, other_resolved),
        "partial_resolver": (missing_resolver, self_resolved),
        "missing_resolver": (missing_resolver,),
    }
    discussions = (DiscussionThread(mr.key, key, notes) for key, notes in notes_by_thread.items())

    metrics = compute_effectiveness([mr], discussions=discussions)["totals"]["metrics"]
    assert metrics["E4"] == {
        "numerator": 2, "denominator": 7, "value": 2 / 7,
        "coverage": {"excluded": 2, "resolved": 5, "unresolved": 2},
    }
    assert metrics["E5"] == {
        "numerator": 1, "denominator": 5, "value": 1 / 5,
        "coverage": {"self": 1, "other": 1, "unknown": 3},
    }


def test_unknown_author_is_not_a_known_actor_or_self_resolver():
    mrs = [
        EffectivenessMR(1, 1, "opened", START, None, "ai_agent", "QA"),
        EffectivenessMR(1, 2, "closed", START, 5, "unclassified", "QA"),
        EffectivenessMR(1, 3, "merged", START, 6, "human", "QA"),
    ]
    discussions = [
        DiscussionThread(mrs[0].key, "unknown_resolver", (DiscussionNote(False, True, True),)),
        DiscussionThread(mrs[0].key, "known_resolver", (DiscussionNote(False, True, True, 5),)),
        DiscussionThread(mrs[1].key, "known_author", (DiscussionNote(False, True, True, 5),)),
    ]
    report = compute_effectiveness(mrs, discussions=discussions, group_by="actor_type")
    unknown = next(group for group in report["groups"] if group["key"] == "unknown")
    assert unknown["mr_count"] == 2
    assert unknown["metrics"]["E5"] == {
        "numerator": 1, "denominator": 3, "value": 1 / 3,
        "coverage": {"self": 1, "other": 0, "unknown": 2},
    }

    only_missing = compute_effectiveness(
        mrs, scope=EffectivenessScope(author_ids=(None,), roles=(None,), actor_types=("unknown",)),
        group_by="author",
    )
    assert [(group["key"], group["mr_count"]) for group in only_missing["groups"]] == [(None, 1)]


def test_core_treats_zero_as_an_opaque_identifier():
    mr = EffectivenessMR(1, 1, "opened", START, author_id=0, actor_type="ai_agent")
    thread = DiscussionThread(mr.key, "one", (DiscussionNote(False, True, True, 0),))
    report = compute_effectiveness(
        [mr], discussions=[thread], scope=EffectivenessScope(author_ids=(0,)), group_by="author",
    )
    assert mr.actor_category == "ai_agent"
    assert report["groups"][0]["key"] == 0
    assert report["totals"]["metrics"]["E5"]["value"] == 1
    assert not EffectivenessScope(author_ids=(None,)).matches(mr)


def test_pipeline_denominators_only_include_executed_checks():
    mrs = [
        EffectivenessMR(1, 1, "opened", START),
        EffectivenessMR(2, 1, "closed", START),
        EffectivenessMR(1, 2, "merged", START),
        EffectivenessMR(1, 3, "opened", START),
    ]
    pipelines = iter([
        PipelineResult(mrs[0].key, lint="success", tests="failed", sast="not_configured"),
        PipelineResult(mrs[1].key, lint="failed", tests="success", sast="missing"),
        PipelineResult(mrs[2].key, lint="not_configured", sast="not_configured"),
    ])
    report = compute_effectiveness(mrs, pipelines=pipelines, group_by="project")
    metrics = report["totals"]["metrics"]
    assert metrics["E6"] == {
        "numerator": 1, "denominator": 2, "value": 0.5,
        "coverage": {"success": 1, "failed": 1, "missing": 1, "not_configured": 1},
    }
    assert metrics["E7"] == {
        "numerator": 1, "denominator": 2, "value": 0.5,
        "coverage": {"success": 1, "failed": 1, "missing": 2, "not_configured": 0},
    }
    assert metrics["E8"] == {
        "numerator": 0, "denominator": 0, "value": None,
        "coverage": {"success": 0, "failed": 0, "missing": 2, "not_configured": 2},
    }
    assert [group["metrics"]["E6"]["value"] for group in report["groups"]] == [1, 0]
    assert [group["metrics"]["E7"]["value"] for group in report["groups"]] == [0, 1]


@pytest.mark.parametrize("group_by, keys", [
    ("project", [1, 2]), ("author", [5, 6]), ("role", ["Backend", "QA"]),
    ("actor_type", ["ai_agent", "human"]),
])
def test_group_and_slice_ratios_use_summed_counts(group_by, keys):
    mrs = [
        EffectivenessMR(1, 1, "merged", START, 5, "ai_agent", "Backend", "v1"),
        EffectivenessMR(2, 1, "closed", START, 6, "human", "QA"),
        EffectivenessMR(2, 2, "closed", START, 6, "human", "QA"),
        EffectivenessMR(2, 3, "opened", START, 6, "human", "QA"),
    ]
    discussions = [
        DiscussionThread(mrs[0].key, "one", (DiscussionNote(False, True, True, 5),)),
        DiscussionThread(mrs[1].key, "one", (DiscussionNote(False, True, True, 5),)),
        DiscussionThread(mrs[1].key, "two", (DiscussionNote(False, True, True, 5),)),
        DiscussionThread(mrs[2].key, "one", (DiscussionNote(False, True, False),)),
    ]
    pipelines = [
        PipelineResult(mrs[0].key, lint="success", sast="success"),
        PipelineResult(mrs[1].key, lint="failed", sast="failed"),
        PipelineResult(mrs[2].key, lint="failed", sast="failed"),
    ]
    report = compute_effectiveness(mrs, discussions=discussions, pipelines=pipelines, group_by=group_by)
    assert [group["key"] for group in report["groups"]] == keys
    assert report["groups"][1]["metrics"]["E4"]["value"] == 1 / 3
    assert report["groups"][1]["metrics"]["E5"]["value"] == 0
    assert report["totals"]["metrics"]["E1"]["value"] == 1 / 4
    assert report["totals"]["metrics"]["E4"]["value"] == 1 / 4
    assert report["totals"]["metrics"]["E5"]["value"] == 1 / 3
    assert report["totals"]["metrics"]["E6"]["value"] == 1 / 3
    assert report["totals"]["metrics"]["E8"]["value"] == 1 / 3
    for name, result in report["totals"]["metrics"].items():
        for field in ("numerator", "denominator"):
            assert result[field] == sum(group["metrics"][name][field] for group in report["groups"])


@pytest.mark.parametrize("bounds", [
    {"created_from": END, "created_to": START},
    {"created_to": datetime(2026, 3, 1)},
])
def test_scope_rejects_reversed_period_or_naive_datetime(bounds):
    with pytest.raises(ValueError):
        EffectivenessScope(**bounds)


@pytest.mark.parametrize("state, created_at, release_tag", [
    ("opened", datetime(2026, 3, 1), None), ("unexpected", START, None),
    ("opened", START, "v1"), ("merged", START, " Unreleased "), ("merged", START, "all"),
])
def test_rejects_invalid_mr(state, created_at, release_tag):
    with pytest.raises(ValueError):
        EffectivenessMR(1, 1, state, created_at, release_tag=release_tag)


def test_invalid_status_and_grouping_fail_explicitly():
    with pytest.raises(ValueError, match="Unknown lint status"):
        PipelineResult((1, 1), lint="skipped")
    with pytest.raises(ValueError, match="Unknown grouping"):
        compute_effectiveness([], group_by="release")


def test_rejects_duplicate_and_orphan_records_before_applying_scope():
    mr = EffectivenessMR(1, 1, "merged", START)
    thread = DiscussionThread(mr.key, "one", ())
    pipeline = PipelineResult(mr.key)
    scope = EffectivenessScope(project_ids=())
    with pytest.raises(ValueError, match="Duplicate MR key"):
        compute_effectiveness([mr, mr], scope=scope)
    with pytest.raises(ValueError, match="Duplicate discussion"):
        compute_effectiveness([mr], discussions=[thread, thread], scope=scope)
    with pytest.raises(ValueError, match="Duplicate pipeline"):
        compute_effectiveness([mr], pipelines=[pipeline, pipeline], scope=scope)
    with pytest.raises(ValueError, match="Discussion references unknown MR key"):
        compute_effectiveness([mr], discussions=[DiscussionThread((2, 1), "one", ())], scope=scope)
    with pytest.raises(ValueError, match="Pipeline references unknown MR key"):
        compute_effectiveness([mr], pipelines=[PipelineResult((2, 1))], scope=scope)
