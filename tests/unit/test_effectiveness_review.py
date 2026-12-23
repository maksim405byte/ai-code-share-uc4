import json
from datetime import UTC, datetime
from math import isnan
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from core.effectiveness import compute_effectiveness
from core.effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)
from core.scoring import (
    MetricThreshold,
    ScoringProfile,
    compare_agent_effectiveness,
    compute_score,
    resolve_role_profile,
)

NOW = datetime(2026, 3, 5, tzinfo=UTC)


def test_individual_note_is_excluded_but_single_note_thread_counts():
    mr = EffectivenessMR(1, 1, "opened", NOW, author_id=1)
    resolved = DiscussionNote(False, True, True, 1)
    discussions = [
        DiscussionThread(mr.key, "individual", (resolved,), individual_note=True),
        DiscussionThread(mr.key, "single", (resolved,)),
        DiscussionThread(mr.key, "system", (DiscussionNote(True, True, False),)),
        DiscussionThread(mr.key, "empty", ()),
        DiscussionThread(mr.key, "nonresolvable", (DiscussionNote(False, False, False),)),
        DiscussionThread(mr.key, "partial", (resolved, DiscussionNote(False, True, False))),
    ]
    metrics = compute_effectiveness([mr], discussions=discussions)["totals"]["metrics"]
    assert metrics["E4"]["coverage"] == {"excluded": 4, "resolved": 1, "unresolved": 1}
    assert metrics["E5"]["coverage"] == {"self": 1, "other": 0, "unknown": 0}
    assert metrics["E4"]["value"] == 0.5
    assert metrics["E5"]["denominator"] == 1


@pytest.mark.parametrize("check, metric", [("lint", "E6"), ("tests", "E7"), ("sast", "E8")])
@pytest.mark.parametrize("status, normalized", [
    ("success", "success"), ("failed", "failed"), ("not_configured", "not_configured"),
    ("missing", "missing"), ("skipped", "missing"), ("canceled", "missing"),
    ("running", "missing"), ("pending", "missing"), ("unknown", "missing"),
    (None, "missing"),
])
def test_pipeline_contract_statuses(check, metric, status, normalized):
    mr = EffectivenessMR(1, 1, "opened", NOW)
    pipeline = PipelineResult(mr.key, **{check: status})
    row = compute_effectiveness([mr], pipelines=[pipeline])["totals"]["metrics"][metric]
    assert getattr(pipeline, check) == normalized
    assert row["coverage"][normalized] == 1
    assert row["numerator"] == int(normalized == "success")
    assert row["denominator"] == int(normalized in ("success", "failed"))


@pytest.mark.parametrize("check", ["lint", "tests", "sast"])
@pytest.mark.parametrize("status", ["manual", "typo", "SUCCESS", [], 1])
def test_invalid_check_status_identifies_check(check, status):
    with pytest.raises(ValueError, match=rf"{check} status"):
        PipelineResult((1, 1), **{check: status})


@pytest.mark.parametrize("resolvers, outcome, expected_score, expected_reasons", [
    ((7,), "other", 0.0, []),
    ((0, 0), "other", 0.0, []),
    ((None,), "unknown", None, ["no_covered_observations", "min_coverage"]),
    ((7, None), "unknown", None, ["no_covered_observations", "min_coverage"]),
    ((7, 8), "unknown", None, ["no_covered_observations", "min_coverage"]),
])
def test_resolver_coverage_for_mr_without_author(resolvers, outcome, expected_score, expected_reasons):
    mr = EffectivenessMR(1, 1, "opened", NOW)
    thread = DiscussionThread(mr.key, "one", tuple(DiscussionNote(False, True, True, r) for r in resolvers))
    totals = compute_effectiveness([mr], discussions=[thread])["totals"]
    result = compute_score(totals, profile=ScoringProfile({"E5": 1}, {"E5": MetricThreshold(1, 1)}))
    e5 = result["metrics"]["E5"]
    assert e5["coverage"][outcome] == 1
    assert (e5["numerator"], e5["denominator"], e5["value"]) == (0, 1, 0)
    assert e5["coverage_ratio"] == int(outcome == "other")
    assert [r["code"] for r in e5["reasons"]] == expected_reasons
    assert result["score"] == expected_score


@pytest.mark.parametrize("same_mr, scope", [
    (True, EffectivenessScope()), (False, EffectivenessScope()), (False, EffectivenessScope(project_ids=())),
])
def test_discussion_ids_are_global_before_filtering(same_mr, scope):
    mrs = [EffectivenessMR(project, 1, "opened", NOW) for project in (10, 20)]
    discussions = [
        DiscussionThread(mrs[0].key, "duplicate", ()),
        DiscussionThread(mrs[0 if same_mr else 1].key, "duplicate", ()),
    ]
    with pytest.raises(ValueError, match="Duplicate discussion"):
        compute_effectiveness(mrs, discussions=discussions, scope=scope)


@pytest.mark.parametrize("metric", ["E4", "E6", "E7", "E8"])
@pytest.mark.parametrize("status", ["missing", "not_configured"])
def test_zero_coverage_without_denominator_reports_both_reasons(metric, status):
    mr = EffectivenessMR(1, 1, "opened", NOW)
    report = compute_effectiveness(
        [mr],
        discussions=[DiscussionThread(mr.key, "empty", ())],
        pipelines=[PipelineResult(mr.key, status, status, status)],
    )
    result = compute_score(report["totals"], profile=ScoringProfile({metric: 1}))
    row = result["metrics"][metric]
    assert row["coverage_ratio"] == row["denominator"] == 0
    assert row["reasons"] == [
        {"code": "min_denominator", "actual": 0, "required": 1},
        {"code": "no_covered_observations", "actual": 0, "required": 1},
    ]
    assert result["score"] is None
    disabled = compute_score(report["totals"], profile=ScoringProfile({"E1": 1, metric: 0}))
    assert disabled["score"] == 0
    assert disabled["metrics"][metric]["reasons"] == []


@pytest.mark.parametrize("configured", [0, 1, 5])
@pytest.mark.parametrize("weight", [0, 1])
def test_applied_minimum_is_reported_even_for_disabled_metric(configured, weight):
    profile = ScoringProfile(weights={"E1": 1, "E6": weight}, thresholds={"E6": MetricThreshold(configured)})
    result = compute_score(compute_effectiveness([])["totals"], profile=profile)
    lint = result["metrics"]["E6"]
    assert lint["min_denominator"] == max(1, configured)
    assert lint["coverage_ratio"] is None
    assert lint["reasons"] == (
        [{"code": "min_denominator", "actual": 0, "required": max(1, configured)}] if weight else []
    )


@pytest.mark.parametrize("field, value", [
    ("project_ids", [1]), ("project_ids", (True,)), ("project_ids", (None,)),
    ("author_ids", "1"), ("author_ids", (False,)), ("author_ids", ("1",)),
    ("roles", "QA"), ("roles", (1,)), ("roles", {"QA"}),
    ("actor_types", "ai_agent"), ("actor_types", ("AI",)), ("actor_types", (None,)),
    ("actor_types", (["human"],)), ("created_from", "2026-03-05T00:00:00Z"),
    ("created_to", datetime(2026, 3, 5)),
])
def test_scope_rejects_bad_filter_types(field, value):
    with pytest.raises(ValueError, match=field):
        EffectivenessScope(**{field: value})


def test_signed_ids_nullable_roles_and_null_sorting():
    mrs = [
        EffectivenessMR(0, -1, "opened", NOW, -2, "ai_agent"),
        EffectivenessMR(-1, 0, "opened", NOW, 0, "human", "QA"),
        EffectivenessMR(0, 0, "opened", NOW),
    ]
    for grouping, keys in (
        ("author", [-2, 0, None]),
        ("role", ["QA", None]),
        ("project", [-1, 0]),
        ("actor_type", ["ai_agent", "human", "unknown"]),
    ):
        assert [row["key"] for row in compute_effectiveness(mrs, group_by=grouping)["groups"]] == keys
    report = compute_effectiveness(
        mrs, scope=EffectivenessScope(project_ids=(0,), author_ids=(-2,), roles=(None,)), group_by="author",
    )
    assert [row["key"] for row in report["groups"]] == [-2]
    assert report["totals"]["mr_count"] == 1


@pytest.mark.parametrize("value", [123, False, ["v1"]])
def test_invalid_release_tag_is_value_error(value):
    with pytest.raises(ValueError, match="release_tag"):
        EffectivenessMR(1, 1, "merged", NOW, release_tag=value)


@pytest.mark.parametrize("value", ["unsupported", ["author"], {}, True, 1])
def test_invalid_grouping_is_value_error(value):
    with pytest.raises(ValueError, match="grouping"):
        compute_effectiveness([], group_by=value)


@pytest.mark.parametrize("role, role_profiles, default", [
    ("QA", {"QA": {}}, ScoringProfile({"E1": 1})),
    ("QA", {"Backend": {}}, ScoringProfile({"E1": 1})),
    ("QA", [], ScoringProfile({"E1": 1})),
    (["QA"], {}, ScoringProfile({"E1": 1})),
    ("QA", {1: ScoringProfile({"E1": 1})}, ScoringProfile({"E1": 1})),
    ("QA", {"QA": ScoringProfile({"E1": 1})}, None),
])
def test_role_profile_validation(role, role_profiles, default):
    with pytest.raises(ValueError, match="role|default"):
        resolve_role_profile(role, role_profiles=role_profiles, default=default)


@pytest.fixture(scope="module")
def fr4_validator():
    path = Path(__file__).resolve().parents[2] / "contracts/effectiveness.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("group_by, bad_key", [
    ("author", "1"), ("author", True), ("role", 1), ("project", None), ("project", "1"),
    ("actor_type", "QA"), ("actor_type", None), (None, "QA"),
])
def test_schema_rejects_keys_incompatible_with_grouping(fr4_validator, group_by, bad_key):
    mr = EffectivenessMR(1, 1, "merged", NOW, 1, "ai_agent", "QA")
    report = compute_effectiveness([mr], group_by=group_by)
    fr4_validator.validate(report)
    group = {"key": bad_key, **report["totals"]}
    report["groups"] = [group]
    assert not fr4_validator.is_valid(report)


@pytest.mark.parametrize("group_by", [None, "author", "actor_type", "role", "project"])
@pytest.mark.parametrize("empty", [False, True])
def test_schema_validates_all_public_outputs_and_json_round_trip(fr4_validator, group_by, empty):
    records = [] if empty else [
        EffectivenessMR(1, 1, "merged", NOW, 1, "ai_agent", "QA"),
        EffectivenessMR(2, 1, "opened", NOW, 2, "ai_agent"),
        EffectivenessMR(2, 2, "closed", NOW, 3, "human"),
        EffectivenessMR(2, 3, "merged", NOW),
    ]
    report = compute_effectiveness(records, group_by=group_by)
    profile = ScoringProfile({"E1": 1, "E3": 3})
    score = compute_score(report["totals"], profile=profile)
    blocked = compute_score(report["totals"], profile=ScoringProfile({"E8": 1}))
    comparison = compare_agent_effectiveness(records, agent_id=1, profile=profile)
    group_scores = [compute_score(group, profile=profile) for group in report["groups"]]
    for item in (report, score, blocked, comparison, *group_scores):
        serialized = json.loads(json.dumps(item, allow_nan=False))
        assert serialized == item
        fr4_validator.validate(serialized)
    assert blocked["score"] is None
    assert score["score"] == (None if empty else 68.75)
    if not empty and group_by == "author":
        assert [item["score"] for item in group_scores] == [100, 75, 0, 100]


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -float("inf")])
def test_standard_json_rejects_nonfinite_scoring_values(fr4_validator, invalid):
    report = compute_effectiveness([])
    report["totals"]["metrics"]["E1"]["value"] = invalid
    with pytest.raises(ValueError, match="E1 value"):
        compute_score(report["totals"], profile=ScoringProfile({"E1": 1}))
    report["totals"]["metrics"]["E1"]["value"] = None
    score = compute_score(report["totals"], profile=ScoringProfile({"E1": 1}))
    score["score"] = invalid
    with pytest.raises(ValueError):
        json.dumps(score, allow_nan=False)
    # The validator receives JSON-compatible values only.
    score["score"] = "NaN" if isnan(invalid) else "Infinity"
    assert not fr4_validator.is_valid(score)


@pytest.mark.parametrize("factory, args, kwargs, field", [
    (EffectivenessMR, (True, 1, "opened", NOW), {}, "project_id"),
    (EffectivenessMR, (1, 1, "opened", NOW), {"author_id": False}, "author_id"),
    (DiscussionNote, (0, True, True), {}, "system"),
    (DiscussionNote, (False, True, True, False), {}, "resolved_by"),
    (DiscussionThread, ((1, 1), "one", None), {}, "notes"),
    (DiscussionThread, ((1, 1), "one", ()), {"individual_note": 1}, "individual_note"),
    (PipelineResult, ([1, 1],), {}, "mr_key"),
    (ScoringProfile, (None,), {}, "weights"),
    (compute_effectiveness, (None,), {}, "records"),
    (compute_effectiveness, ([{}],), {}, "records"),
    (compute_effectiveness, ([],), {"scope": {}}, "scope"),
    (compute_score, ({},), {"profile": ScoringProfile({"E1": 1})}, "totals"),
    (compute_score, ({},), {"profile": {}}, "profile"),
    (compare_agent_effectiveness, ([],), {"agent_id": 1, "profile": {}}, "profile"),
])
def test_adjacent_public_inputs_have_explicit_validation(factory, args, kwargs, field):
    with pytest.raises(ValueError, match=field):
        factory(*args, **kwargs)
