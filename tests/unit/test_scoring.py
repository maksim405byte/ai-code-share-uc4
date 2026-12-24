import json
from datetime import UTC, datetime, timedelta
from math import fsum

import pytest

from core.effectiveness import compute_effectiveness
from core.effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)
from core.scoring import (
    DEMO_EQUAL_WEIGHTS,
    MetricThreshold,
    ScoringProfile,
    compare_agent_effectiveness,
    compute_score,
    resolve_role_profile,
)

START = datetime(2026, 3, 1, tzinfo=UTC)
END = START + timedelta(days=1)


def _snapshot():
    mrs = [
        EffectivenessMR(1, 1, "merged", START, 42, "ai_agent", release_tag="v1"),
        EffectivenessMR(1, 2, "closed", START, 42, "ai_agent"),
        EffectivenessMR(1, 3, "opened", START, 42, "ai_agent"),
        EffectivenessMR(1, 4, "merged", START, 42, "ai_agent"),
    ]
    discussions = [
        DiscussionThread(mrs[0].key, "self", (DiscussionNote(False, True, True, 42),)),
        DiscussionThread(mrs[0].key, "other", (DiscussionNote(False, True, True, 43),)),
        DiscussionThread(mrs[1].key, "unknown", (DiscussionNote(False, True, True),)),
        DiscussionThread(mrs[2].key, "unresolved", (DiscussionNote(False, True, False),)),
        DiscussionThread(mrs[3].key, "excluded", (DiscussionNote(True, True, False),)),
    ]
    pipelines = [
        PipelineResult(mrs[0].key, lint="success", tests="failed", sast="success"),
        PipelineResult(mrs[1].key, lint="failed", tests="success", sast="not_configured"),
        PipelineResult(mrs[2].key, lint="not_configured"),
    ]
    return compute_effectiveness(mrs, discussions=discussions, pipelines=pipelines)["totals"]


def test_score_explains_all_metrics_and_inverts_e3_and_e4():
    totals = _snapshot()
    result = compute_score(totals, profile=DEMO_EQUAL_WEIGHTS)
    expected_values = (1 / 2, 1 / 4, 1 / 4, 1 / 4, 1 / 3, 1 / 2, 1 / 2, 1)
    expected_qualities = (1 / 2, 1 / 4, 3 / 4, 3 / 4, 1 / 3, 1 / 2, 1 / 2, 1)
    expected_coverage = (1, 1, 1, 4 / 5, 2 / 3, 1 / 2, 1 / 2, 1 / 4)
    assert result["profile"] == "demo_equal_weights"
    assert result["mr_count"] == 4
    for metric, value, quality, coverage in zip(
        totals["metrics"], expected_values, expected_qualities, expected_coverage,
    ):
        row = result["metrics"][metric]
        assert row["value"] == value
        assert row["normalized_value"] == quality
        assert row["contribution"] == pytest.approx(100 * quality / 8)
        assert row["weight"] == 1
        assert row["coverage_ratio"] == coverage
        assert row["reasons"] == []
        for field in ("numerator", "denominator", "coverage"):
            assert row[field] == totals["metrics"][metric][field]
    assert result["score"] == pytest.approx(100 * fsum(expected_qualities) / 8)
    assert result["score"] == pytest.approx(fsum(row["contribution"] for row in result["metrics"].values()))
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_custom_weights_and_exact_thresholds():
    profile = ScoringProfile(
        {"E1": 1, "E3": 3, "E5": 0, "E6": 2},
        {"E5": MetricThreshold(20, 1), "E6": MetricThreshold(2, 0.5)},
    )
    result = compute_score(_snapshot(), profile=profile)
    assert result["score"] == pytest.approx(62.5)
    assert result["metrics"]["E5"]["reasons"] == []
    assert result["metrics"]["E5"]["contribution"] == 0
    assert result["metrics"]["E8"]["weight"] == 0


def test_insufficient_counts_and_coverage_block_entire_score():
    profile = ScoringProfile(
        {"E1": 1, "E5": 1, "E6": 1},
        {"E5": MetricThreshold(4, 0.8), "E6": MetricThreshold(2, 0.6)},
    )
    result = compute_score(_snapshot(), profile=profile)
    assert result["score"] is None
    assert result["metrics"]["E1"]["contribution"] is None
    assert result["metrics"]["E1"]["normalized_value"] == 0.5
    assert result["metrics"]["E5"]["reasons"] == [
        {"code": "min_denominator", "actual": 3, "required": 4},
        {"code": "min_coverage", "actual": 2 / 3, "required": 0.8},
    ]
    assert result["metrics"]["E6"]["coverage"] == {
        "success": 1, "failed": 1, "missing": 1, "not_configured": 1,
    }
    assert result["metrics"]["E6"]["reasons"] == [
        {"code": "min_coverage", "actual": 0.5, "required": 0.6},
    ]


def test_e5_with_all_resolvers_unknown_has_no_covered_observations():
    mr = EffectivenessMR(1, 1, "opened", START, author_id=1)
    thread = DiscussionThread(mr.key, "one", (DiscussionNote(False, True, True),))
    totals = compute_effectiveness([mr], discussions=[thread])["totals"]
    result = compute_score(totals, profile=ScoringProfile({"E5": 1}))
    row = result["metrics"]["E5"]
    assert row["value"] == 0
    assert row["denominator"] == 1
    assert row["coverage_ratio"] == 0
    assert row["reasons"] == [{"code": "no_covered_observations", "actual": 0, "required": 1}]
    assert result["score"] is None


@pytest.mark.parametrize("status", ["missing", "not_configured"])
def test_pipeline_absence_is_not_scored_as_failed(status):
    mr = EffectivenessMR(1, 1, "opened", START)
    totals = compute_effectiveness([mr], pipelines=[PipelineResult(mr.key, lint=status)])["totals"]
    result = compute_score(totals, profile=ScoringProfile({"E6": 1}))
    assert result["score"] is None
    row = result["metrics"]["E6"]
    assert row["value"] is row["normalized_value"] is row["contribution"] is None
    assert row["coverage"] == {"success": 0, "failed": 0, "missing": 0, "not_configured": 0} | {status: 1}
    assert row["coverage_ratio"] == 0
    assert row["reasons"] == [
        {"code": "min_denominator", "actual": 0, "required": 1},
        {"code": "no_covered_observations", "actual": 0, "required": 1},
    ]


def test_empty_report_with_zero_minimum_still_requires_data():
    profile = ScoringProfile({"E3": 1}, {"E3": MetricThreshold(0, 0.5)})
    result = compute_score(compute_effectiveness([])["totals"], profile=profile)
    assert result["score"] is None
    assert result["metrics"]["E3"]["normalized_value"] is None
    assert result["metrics"]["E3"]["reasons"] == [
        {"code": "min_denominator", "actual": 0, "required": 1},
        {"code": "min_coverage", "actual": None, "required": 0.5},
    ]


def test_missing_value_blocks_scoring_even_when_counts_are_present():
    totals = _snapshot()
    totals["metrics"]["E3"]["value"] = None
    result = compute_score(totals, profile=ScoringProfile({"E1": 1, "E3": 3}))
    assert result["score"] is None
    assert result["metrics"]["E1"]["contribution"] is None
    assert result["metrics"]["E3"]["reasons"] == [{"code": "missing_value", "actual": None, "required": None}]


@pytest.mark.parametrize("state, lint, expected", [("merged", "success", 100), ("closed", "failed", 0)])
def test_full_score_scale_with_large_valid_weights(state, lint, expected):
    mr = EffectivenessMR(1, 1, state, START)
    totals = compute_effectiveness([mr], pipelines=[PipelineResult(mr.key, lint=lint)])["totals"]
    profile = ScoringProfile({"E1": 1e308, "E3": 1e308, "E6": 1e308})
    assert compute_score(totals, profile=profile)["score"] == expected


@pytest.mark.parametrize("weights", [
    {}, {"E1": 0}, {"E1": -1}, {"E1": float("inf")}, {"E1": -float("inf")},
    {"E1": float("nan")}, {"E1": True}, {"E1": "1"}, {"E1": 10**400}, {"E9": 1},
])
def test_invalid_weights_are_rejected(weights):
    with pytest.raises(ValueError):
        ScoringProfile(weights)


@pytest.mark.parametrize("kwargs", [
    {"min_denominator": -1}, {"min_denominator": 1.5}, {"min_denominator": True},
    {"min_coverage": -0.5}, {"min_coverage": 1.1}, {"min_coverage": float("nan")},
    {"min_coverage": float("inf")}, {"min_coverage": False},
])
def test_invalid_thresholds_are_rejected(kwargs):
    with pytest.raises(ValueError):
        MetricThreshold(**kwargs)


def test_invalid_profile_fields_and_input_mappings_are_copied():
    with pytest.raises(ValueError, match="Unknown metric in thresholds"):
        ScoringProfile({"E1": 1}, {"E9": MetricThreshold()})
    with pytest.raises(ValueError, match="must be a MetricThreshold"):
        ScoringProfile({"E1": 1}, {"E1": {"min_coverage": 0}})
    with pytest.raises(ValueError, match="non-blank"):
        ScoringProfile({"E1": 1}, name=" ")

    weights = {"E1": 1}
    thresholds = {"E1": MetricThreshold(2, 0.5)}
    profile = ScoringProfile(weights, thresholds)
    weights["E1"] = 0
    thresholds.clear()
    assert profile.weights == {"E1": 1}
    assert profile.thresholds == {"E1": MetricThreshold(2, 0.5)}
    with pytest.raises(TypeError):
        profile.weights["E1"] = 0


def test_role_profile_resolution_has_explicit_fallback():
    qa = ScoringProfile({"E7": 2}, name="qa-example")
    default = ScoringProfile({"E1": 1}, name="local-default")
    roles = {"QA": qa}
    assert resolve_role_profile("QA", role_profiles=roles, default=default) is qa
    assert resolve_role_profile("Backend", role_profiles=roles, default=default) is default
    assert resolve_role_profile(None, role_profiles=roles, default=default) is default


def test_comparison_uses_common_scope_and_pools_raw_observations():
    mrs = [
        EffectivenessMR(1, 1, "merged", START, 1, "ai_agent", "QA"),
        EffectivenessMR(1, 2, "opened", START, 1, "ai_agent", "QA"),
        EffectivenessMR(1, 3, "merged", START, 2, "ai_agent", "QA"),
        EffectivenessMR(1, 4, "closed", START, 3, "ai_agent", "Backend"),
        EffectivenessMR(1, 5, "closed", START, 3, "ai_agent", "Backend"),
        EffectivenessMR(1, 6, "closed", START, 3, "ai_agent", "Backend"),
        EffectivenessMR(1, 7, "opened", START, 4, "human", "QA"),
        EffectivenessMR(1, 8, "merged", START, 5, "unknown", "QA"),
        EffectivenessMR(1, 9, "merged", START, None, "ai_agent", "QA"),
        EffectivenessMR(1, 10, "merged", END, 4, "human", "QA"),
        EffectivenessMR(2, 3, "closed", START, 2, "ai_agent", "QA"),
        EffectivenessMR(1, 11, "merged", START, 4, "human", "Other"),
    ]
    scope = EffectivenessScope(
        created_from=START, created_to=END, project_ids=(1,), roles=("QA", "Backend"),
    )
    discussions = [
        DiscussionThread(mrs[2].key, "one", (DiscussionNote(False, True, True, 2),)),
        DiscussionThread(mrs[3].key, "two", (DiscussionNote(False, True, False),)),
        DiscussionThread(mrs[4].key, "three", (DiscussionNote(False, True, False),)),
    ]
    pipelines = [
        PipelineResult(mrs[2].key, lint="success"),
        PipelineResult(mrs[3].key, lint="failed"),
        PipelineResult(mrs[4].key, lint="failed"),
        PipelineResult(mrs[7].key, lint="success"),
    ]
    profile = ScoringProfile({"E1": 3, "E3": 1}, name="QA example")
    report = compare_agent_effectiveness(
        iter(mrs), agent_id=1, profile=profile, scope=scope,
        discussions=iter(discussions), pipelines=iter(pipelines),
    )
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert report["agent"]["agent_id"] == 1
    assert report["agent"]["mr_count"] == 2
    assert report["agent"]["score"] == 62.5
    assert report["humans"]["mr_count"] == 1
    assert report["humans"]["score"] == 25
    assert [(peer["agent_id"], peer["score"]) for peer in report["peers"]] == [(2, 100), (3, 0)]
    others = report["other_agents"]
    assert others["mr_count"] == 4
    assert others["score"] == 25
    assert others["metrics"]["E1"]["numerator"] == 1
    assert others["metrics"]["E1"]["denominator"] == 4
    assert others["metrics"]["E4"]["value"] == 2 / 3
    assert others["metrics"]["E6"]["value"] == 1 / 3
    for cohort in (report["agent"], report["humans"], others, *report["peers"]):
        assert cohort["profile"] == profile.name
        assert cohort["metrics"]["E1"]["weight"] == 3
        assert cohort["metrics"]["E3"]["weight"] == 1


def test_comparison_honors_actor_and_author_filters_even_when_results_are_empty():
    mrs = [
        EffectivenessMR(1, 1, "merged", START, 1, "ai_agent"),
        EffectivenessMR(1, 2, "opened", START, 2, "ai_agent"),
        EffectivenessMR(1, 3, "opened", START, 3, "human"),
        EffectivenessMR(1, 4, "opened", START, 4, "human"),
    ]
    profile = ScoringProfile({"E1": 1})
    report = compare_agent_effectiveness(
        mrs, agent_id=1, profile=profile,
        scope=EffectivenessScope(author_ids=(1, 2, 3), actor_types=("human",)),
    )
    assert report["agent"]["score"] is None
    assert report["agent"]["mr_count"] == 0
    assert report["humans"]["mr_count"] == 1
    assert report["other_agents"]["mr_count"] == 0
    assert report["other_agents"]["score"] is None
    assert report["peers"] == []
    with pytest.raises(ValueError, match="agent_id must be an integer"):
        compare_agent_effectiveness([], agent_id=None, profile=profile)
