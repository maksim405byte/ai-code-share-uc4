from typing import Any, Literal

from pydantic import BaseModel, Field, StrictFloat, StrictInt, StrictStr, field_validator

MetricName = Literal["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8"]
GroupBy = Literal["author", "actor_type", "role", "project"]


class MetricResult(BaseModel):
    value: float | None
    numerator: int
    denominator: int
    coverage: dict[str, int]


class Metrics(BaseModel):
    E1: MetricResult
    E2: MetricResult
    E3: MetricResult
    E4: MetricResult
    E5: MetricResult
    E6: MetricResult
    E7: MetricResult
    E8: MetricResult


class EffectivenessTotals(BaseModel):
    mr_count: int
    metrics: Metrics


class EffectivenessGroup(EffectivenessTotals):
    key: int | str | None


class EffectivenessReport(BaseModel):
    group_by: GroupBy | None
    totals: EffectivenessTotals
    groups: list[EffectivenessGroup]


class Insufficiency(BaseModel):
    code: str
    actual: float | None = None
    required: float | None = None


class ScoredMetric(MetricResult):
    weight: float
    normalized_value: float | None
    contribution: float | None
    coverage_ratio: float | None
    min_denominator: int
    min_coverage: float
    reasons: list[Insufficiency]


class ScoreResult(BaseModel):
    score: float | None
    profile: str | None
    mr_count: int
    metrics: dict[MetricName, ScoredMetric]


class AgentScore(ScoreResult):
    agent_id: int


class AgentComparison(BaseModel):
    agent: AgentScore
    humans: ScoreResult
    other_agents: ScoreResult
    peers: list[AgentScore]


class ScoreRequest(BaseModel):
    weights: dict[MetricName, StrictFloat | StrictInt]
    thresholds: dict[MetricName, dict[str, Any]] = Field(default_factory=dict)
    name: StrictStr | None = None
    group_by: GroupBy = "actor_type"
    created_from: StrictStr | None = None
    created_to: StrictStr | None = None
    project_ids: list[StrictInt] | None = None
    author_ids: list[StrictInt | None] | None = None
    actor_types: list[Literal["ai_agent", "human", "unknown"]] | None = None
    roles: list[StrictStr | None] | None = None

    @field_validator("weights", mode="before")
    @classmethod
    def _weights_not_bool(cls, v):
        if isinstance(v, dict):
            for k, val in v.items():
                if isinstance(val, bool):
                    raise ValueError(f"weight for {k} must be a number, not bool")
        return v