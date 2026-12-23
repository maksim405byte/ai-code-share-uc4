"""FR-4 score and agent comparison over normalized effectiveness data."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from math import fsum
from sys import float_info
from types import MappingProxyType
from typing import Literal, TypedDict

from .effectiveness import (
    EFFECTIVENESS_METRICS,
    EffectivenessMetric,
    EffectivenessTotals,
    MetricResult,
    _Counts,
    _observations,
)
from .effectiveness_models import (
    DEFAULT_EFFECTIVENESS_SCOPE,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)


@dataclass(frozen=True)
class MetricThreshold:
    min_denominator: int = 1
    min_coverage: float = 0.0

    def __post_init__(self) -> None:
        if type(self.min_denominator) is not int or self.min_denominator < 0:
            raise ValueError("min_denominator must be a non-negative integer")
        if type(self.min_coverage) not in (int, float) or not 0 <= self.min_coverage <= 1:
            raise ValueError("min_coverage must be a finite number between 0 and 1")


@dataclass(frozen=True)
class ScoringProfile:
    weights: Mapping[EffectivenessMetric, float]
    thresholds: Mapping[EffectivenessMetric, MetricThreshold] = field(default_factory=dict)
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.weights, Mapping) or not isinstance(self.thresholds, Mapping):
            raise ValueError("weights and thresholds must be mappings by metric")  # noqa: TRY004 - FR-4 input contract
        weights = dict(self.weights)
        thresholds = dict(self.thresholds)
        for metric, weight in weights.items():
            if metric not in EFFECTIVENESS_METRICS:
                raise ValueError(f"Unknown metric in weights: {metric!r}")
            if type(weight) not in (int, float) or not 0 <= weight <= float_info.max:
                raise ValueError(f"Weight for {metric} must be a finite non-negative number")
        if not any(weights.values()):
            raise ValueError("Sum of weights must be positive")
        for metric, threshold in thresholds.items():
            if metric not in EFFECTIVENESS_METRICS:
                raise ValueError(f"Unknown metric in thresholds: {metric!r}")
            if not isinstance(threshold, MetricThreshold):
                raise ValueError(f"Threshold for {metric} must be a MetricThreshold")  # noqa: TRY004 - FR-4 input contract
        if self.name is not None and (not isinstance(self.name, str) or not self.name.strip()):
            raise ValueError("Profile name must be None or a non-blank string")
        object.__setattr__(self, "weights", MappingProxyType(weights))
        object.__setattr__(self, "thresholds", MappingProxyType(thresholds))


DEMO_EQUAL_WEIGHTS = ScoringProfile(
    weights={metric: 1.0 for metric in EFFECTIVENESS_METRICS}, name="demo_equal_weights",
)
_DEFAULT_THRESHOLD = MetricThreshold()


class Insufficiency(TypedDict):
    code: Literal["min_denominator", "missing_value", "no_covered_observations", "min_coverage"]
    actual: int | float | None
    required: int | float | None


class ScoredMetric(MetricResult):
    weight: float
    normalized_value: float | None
    contribution: float | None
    coverage_ratio: float | None
    min_denominator: int
    min_coverage: float
    reasons: list[Insufficiency]


class ScoreResult(TypedDict):
    score: float | None
    profile: str | None
    mr_count: int
    metrics: dict[EffectivenessMetric, ScoredMetric]


class AgentScore(ScoreResult):
    agent_id: int


class AgentComparison(TypedDict):
    agent: AgentScore
    humans: ScoreResult
    other_agents: ScoreResult
    peers: list[AgentScore]


def resolve_role_profile(
    role: str | None, *, role_profiles: Mapping[str, ScoringProfile], default: ScoringProfile,
) -> ScoringProfile:
    """Resolve the target role once, using the caller's fallback for an unmapped role."""
    if role is not None and not isinstance(role, str):
        raise ValueError("role must be a string or None")
    if not isinstance(default, ScoringProfile):
        raise ValueError("default must be a ScoringProfile")  # noqa: TRY004 - FR-4 input contract
    if not isinstance(role_profiles, Mapping) or any(
        not isinstance(key, str) or not isinstance(profile, ScoringProfile)
        for key, profile in role_profiles.items()
    ):
        raise ValueError("role_profiles must map role strings to ScoringProfile values")
    return role_profiles.get(role, default) if role is not None else default


def _coverage_ratio(metric: EffectivenessMetric, result: MetricResult) -> float | None:
    coverage = result["coverage"]
    denominator = result["denominator"]
    covered = denominator
    base = denominator
    if metric == "E4":
        base += coverage["excluded"]
    elif metric == "E5":
        covered = coverage["self"] + coverage["other"]
    elif metric in ("E6", "E7", "E8"):
        base += coverage["missing"] + coverage["not_configured"]
    return covered / base if base else None


def _explain_metric(
    metric: EffectivenessMetric, result: MetricResult, weight: float, threshold: MetricThreshold,
) -> ScoredMetric:
    value = result["value"]
    if value is not None and (type(value) not in (int, float) or not 0 <= value <= 1):
        raise ValueError(f"{metric} value must be a ratio between 0 and 1 or None")
    quality = 1 - value if value is not None and metric in ("E3", "E4") else value
    coverage_ratio = _coverage_ratio(metric, result)
    reasons: list[Insufficiency] = []
    required_denominator = max(1, threshold.min_denominator)
    if weight > 0:
        denominator = result["denominator"]
        if denominator < required_denominator:
            reasons.append({
                "code": "min_denominator", "actual": denominator, "required": required_denominator,
            })
        elif value is None:
            reasons.append({"code": "missing_value", "actual": None, "required": None})
        if coverage_ratio == 0:
            reasons.append({"code": "no_covered_observations", "actual": 0, "required": 1})
        if threshold.min_coverage > 0 and (coverage_ratio is None or coverage_ratio < threshold.min_coverage):
            reasons.append({
                "code": "min_coverage", "actual": coverage_ratio, "required": threshold.min_coverage,
            })
    return {
        **result,
        "coverage": result["coverage"].copy(),
        "weight": weight,
        "normalized_value": quality,
        "coverage_ratio": coverage_ratio,
        "contribution": 0.0 if weight == 0 else None,
        "min_denominator": required_denominator,
        "min_coverage": threshold.min_coverage,
        "reasons": reasons,
    }


def compute_score(totals: EffectivenessTotals, *, profile: ScoringProfile) -> ScoreResult:
    """Score one slice or group from compute_effectiveness with an explicit profile."""
    if not isinstance(profile, ScoringProfile):
        raise ValueError("profile must be a ScoringProfile")  # noqa: TRY004 - FR-4 input contract
    if not isinstance(totals, Mapping):
        raise ValueError("totals must be a breakdown from compute_effectiveness")  # noqa: TRY004 - FR-4 input contract
    try:
        mr_count = totals["mr_count"]
        metrics = {
            metric: _explain_metric(
                metric, totals["metrics"][metric], profile.weights.get(metric, 0.0),
                profile.thresholds.get(metric, _DEFAULT_THRESHOLD),
            )
            for metric in EFFECTIVENESS_METRICS
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("totals must contain mr_count and the E1–E8 metric breakdowns") from exc
    score = None
    if not any(item["reasons"] for item in metrics.values()):
        # Scaling the weights keeps sums finite even for very large valid weights.
        max_weight = max(profile.weights.values())
        total_weight = fsum(weight / max_weight for weight in profile.weights.values())
        terms = []
        for item in metrics.values():
            if item["weight"] == 0:
                continue
            quality = item["normalized_value"]
            assert quality is not None
            term = (item["weight"] / max_weight) * quality
            item["contribution"] = 100 * (term / total_weight)
            terms.append(term)
        score = 100 * (fsum(terms) / total_weight)
    return {"score": score, "profile": profile.name, "mr_count": mr_count, "metrics": metrics}


def compare_agent_effectiveness(
    records: Iterable[EffectivenessMR],
    *,
    agent_id: int,
    profile: ScoringProfile,
    discussions: Iterable[DiscussionThread] = (),
    pipelines: Iterable[PipelineResult] = (),
    scope: EffectivenessScope = DEFAULT_EFFECTIVENESS_SCOPE,
) -> AgentComparison:
    """Compare the selected agent with humans and peers on the same scoped snapshot."""
    if type(agent_id) is not int:
        raise ValueError("agent_id must be an integer")
    if not isinstance(profile, ScoringProfile):
        raise ValueError("profile must be a ScoringProfile")  # noqa: TRY004 - FR-4 input contract
    selected = _Counts()
    humans = _Counts()
    other_agents = _Counts()
    peers: defaultdict[int, _Counts] = defaultdict(_Counts)
    for mr, threads, pipeline in _observations(
        records, discussions=discussions, pipelines=pipelines, scope=scope,
    ):
        category = mr.actor_category
        if category == "human":
            humans.add(mr, threads, pipeline)
        elif category == "ai_agent" and mr.author_id is not None:
            if mr.author_id == agent_id:
                selected.add(mr, threads, pipeline)
            else:
                other_agents.add(mr, threads, pipeline)
                peers[mr.author_id].add(mr, threads, pipeline)

    return {
        "agent": {"agent_id": agent_id, **compute_score(selected.result(), profile=profile)},
        "humans": compute_score(humans.result(), profile=profile),
        "other_agents": compute_score(other_agents.result(), profile=profile),
        "peers": [
            {"agent_id": peer_id, **compute_score(peers[peer_id].result(), profile=profile)}
            for peer_id in sorted(peers)
        ],
    }
