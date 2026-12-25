"""Pure FR-4 effectiveness calculations over a normalized MR snapshot."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Literal, TypedDict

from .effectiveness_models import (
    CHECK_STATUSES,
    DEFAULT_EFFECTIVENESS_SCOPE,
    CheckStatus,
    DiscussionThread,
    EffectivenessMR,
    EffectivenessScope,
    PipelineResult,
)
from .models import ActorCategory, MRKey

EffectivenessGroupBy = Literal["author", "actor_type", "role", "project"]
EffectivenessMetric = Literal["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8"]
EFFECTIVENESS_METRICS: tuple[EffectivenessMetric, ...] = ("E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8")
GroupKey = int | str | None
ResolverOutcome = Literal["self", "other", "unknown"]
ThreadOutcome = Literal["excluded", "unresolved"] | ResolverOutcome
CheckName = Literal["lint", "tests", "sast"]
ExclusionReason = Literal["individual_note", "no_notes", "no_resolvable_notes"]
_MR_STATES = ("opened", "closed", "merged")
_RESOLVER_OUTCOMES: tuple[ResolverOutcome, ...] = ("self", "other", "unknown")
_MR_NUMERATORS: dict[EffectivenessMetric, str] = {"E1": "merged", "E2": "released", "E3": "closed"}
_CHECK_METRICS: dict[EffectivenessMetric, CheckName] = {"E6": "lint", "E7": "tests", "E8": "sast"}
_GROUP_KEYS: dict[EffectivenessGroupBy, Callable[[EffectivenessMR], GroupKey]] = {
    "author": lambda mr: mr.author_id,
    "actor_type": lambda mr: mr.actor_category,
    "role": lambda mr: mr.actor_role,
    "project": lambda mr: mr.project_id,
}


class MetricResult(TypedDict):
    value: float | None
    numerator: int
    denominator: int
    coverage: dict[str, int]


class EffectivenessTotals(TypedDict):
    mr_count: int
    metrics: dict[EffectivenessMetric, MetricResult]


class EffectivenessGroup(EffectivenessTotals):
    key: GroupKey


class EffectivenessReport(TypedDict):
    group_by: EffectivenessGroupBy | None
    totals: EffectivenessTotals
    groups: list[EffectivenessGroup]


class EffectivenessTraceTotals(MetricResult):
    mr_count: int


class EffectivenessTraceGroup(EffectivenessTraceTotals):
    key: GroupKey


class _TraceContext(TypedDict):
    project_id: int
    iid: int
    group_key: GroupKey
    author_id: int | None
    actor_type: ActorCategory
    role: str | None


class _TraceContribution(TypedDict):
    status: str
    numerator_contribution: int
    denominator_contribution: int
    coverage: dict[str, int]


class MRTraceRow(_TraceContext, _TraceContribution):
    kind: Literal["mr"]
    created_at: str
    release_tag: str | None


class TraceNote(TypedDict):
    note_id: int | None
    system: bool
    resolvable: bool
    resolved: bool
    resolved_by: int | None


class ThreadTraceRow(_TraceContext, _TraceContribution):
    kind: Literal["thread"]
    discussion_id: str
    individual_note: bool
    exclusion_reason: ExclusionReason | None
    resolver_status: str | None
    resolved_by: int | None
    notes: list[TraceNote]


class CheckTraceRow(_TraceContext, _TraceContribution):
    kind: Literal["check"]
    check: CheckName
    has_pipeline: bool
    run_seq: int | None


EffectivenessTraceRow = MRTraceRow | ThreadTraceRow | CheckTraceRow


class EffectivenessTraceReport(TypedDict):
    metric: EffectivenessMetric
    group_by: EffectivenessGroupBy | None
    totals: EffectivenessTraceTotals
    groups: list[EffectivenessTraceGroup]
    rows: list[EffectivenessTraceRow]


def _metric(numerator: int, denominator: int, coverage: dict[str, int]) -> MetricResult:
    return {
        "value": numerator / denominator if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "coverage": coverage,
    }


def _mr_metric(
    metric: EffectivenessMetric, states: Mapping[str, int], released: int,
) -> MetricResult:
    coverage = {state: states.get(state, 0) for state in _MR_STATES}
    denominator = sum(coverage.values())
    if metric == "E2":
        coverage["released"] = released
    return _metric(coverage[_MR_NUMERATORS[metric]], denominator, coverage)


def _thread_metric(metric: EffectivenessMetric, outcomes: Mapping[ThreadOutcome, int]) -> MetricResult:
    resolution = {status: outcomes.get(status, 0) for status in _RESOLVER_OUTCOMES}
    resolved = sum(resolution.values())
    if metric == "E5":
        return _metric(resolution["self"], resolved, resolution)
    unresolved = outcomes.get("unresolved", 0)
    return _metric(unresolved, unresolved + resolved, {
        "excluded": outcomes.get("excluded", 0), "resolved": resolved, "unresolved": unresolved,
    })


def _check_metric(statuses: Mapping[CheckStatus, int]) -> MetricResult:
    coverage = {status: statuses.get(status, 0) for status in CHECK_STATUSES}
    return _metric(coverage["success"], coverage["success"] + coverage["failed"], coverage)


def _check_status(pipeline: PipelineResult | None, check: CheckName) -> CheckStatus:
    return getattr(pipeline, check) if pipeline is not None else "missing"


@dataclass(frozen=True)
class _ThreadObservation:
    thread: DiscussionThread
    outcome: ThreadOutcome
    resolved_by: int | None = None
    exclusion_reason: ExclusionReason | None = None
    ambiguous: bool = False


_Observation = tuple[EffectivenessMR, tuple[_ThreadObservation, ...], PipelineResult | None]


def _classify_thread(thread: DiscussionThread, author_id: int | None) -> _ThreadObservation:
    if thread.individual_note:
        return _ThreadObservation(thread, "excluded", exclusion_reason="individual_note")
    if not thread.notes:
        return _ThreadObservation(thread, "excluded", exclusion_reason="no_notes")
    eligible = [note for note in thread.notes if note.resolvable and not note.system]
    if not eligible:
        return _ThreadObservation(thread, "excluded", exclusion_reason="no_resolvable_notes")
    if any(not note.resolved for note in eligible):
        return _ThreadObservation(thread, "unresolved")
    resolvers = {note.resolved_by for note in eligible}
    if len(resolvers) != 1 or None in resolvers:
        return _ThreadObservation(thread, "unknown", ambiguous=len(resolvers - {None}) > 1)
    resolved_by = next(iter(resolvers))
    return _ThreadObservation(thread, "self" if resolved_by == author_id else "other", resolved_by)


@dataclass
class _Counts:
    states: Counter[str] = field(default_factory=Counter)
    released: int = 0
    threads: Counter[ThreadOutcome] = field(default_factory=Counter)
    checks: dict[CheckName, Counter[CheckStatus]] = field(
        default_factory=lambda: {check: Counter() for check in _CHECK_METRICS.values()}
    )

    def add(
        self, mr: EffectivenessMR, threads: tuple[_ThreadObservation, ...], pipeline: PipelineResult | None,
    ) -> None:
        self.states[mr.state] += 1
        self.released += int(mr.release_tag is not None)
        self.threads.update(thread.outcome for thread in threads)
        for check, counts in self.checks.items():
            counts[_check_status(pipeline, check)] += 1

    def metric(self, metric: EffectivenessMetric) -> MetricResult:
        if metric in _MR_NUMERATORS:
            return _mr_metric(metric, self.states, self.released)
        if metric in ("E4", "E5"):
            return _thread_metric(metric, self.threads)
        return _check_metric(self.checks[_CHECK_METRICS[metric]])

    def result(self) -> EffectivenessTotals:
        return {
            "mr_count": self.states.total(),
            "metrics": {metric: self.metric(metric) for metric in EFFECTIVENESS_METRICS},
        }

    def trace_totals(self, metric: EffectivenessMetric) -> EffectivenessTraceTotals:
        return {"mr_count": self.states.total(), **self.metric(metric)}


def _observations(
    records: Iterable[EffectivenessMR],
    *,
    discussions: Iterable[DiscussionThread],
    pipelines: Iterable[PipelineResult],
    scope: EffectivenessScope,
) -> Iterator[_Observation]:
    """Validate a snapshot and yield the observations used by each selected MR."""
    if not isinstance(scope, EffectivenessScope):
        raise ValueError("scope must be an EffectivenessScope")  # noqa: TRY004 - FR-4 input contract
    for name, value in (("records", records), ("discussions", discussions), ("pipelines", pipelines)):
        if not isinstance(value, Iterable) or isinstance(value, (str, bytes)):
            raise ValueError(f"{name} must be an iterable of normalized records")  # noqa: TRY004 - FR-4 input contract
    mrs: dict[MRKey, EffectivenessMR] = {}
    for mr in records:
        if not isinstance(mr, EffectivenessMR):
            raise ValueError("records must contain EffectivenessMR")  # noqa: TRY004 - FR-4 input contract
        if mr.key in mrs:
            raise ValueError(f"Duplicate MR key (project_id, iid): {mr.key!r}")
        mrs[mr.key] = mr

    thread_ids: set[str] = set()
    threads_by_mr: defaultdict[MRKey, list[DiscussionThread]] = defaultdict(list)
    for thread in discussions:
        if not isinstance(thread, DiscussionThread):
            raise ValueError("discussions must contain DiscussionThread")  # noqa: TRY004 - FR-4 input contract
        if thread.mr_key not in mrs:
            raise ValueError(f"Discussion references unknown MR key: {thread.mr_key!r}")
        if thread.discussion_id in thread_ids:
            raise ValueError(f"Duplicate discussion ID: {thread.discussion_id!r}")
        thread_ids.add(thread.discussion_id)
        threads_by_mr[thread.mr_key].append(thread)

    pipelines_by_mr: dict[MRKey, PipelineResult] = {}
    for pipeline in pipelines:
        if not isinstance(pipeline, PipelineResult):
            raise ValueError("pipelines must contain PipelineResult")  # noqa: TRY004 - FR-4 input contract
        if pipeline.mr_key not in mrs:
            raise ValueError(f"Pipeline references unknown MR key: {pipeline.mr_key!r}")
        if pipeline.mr_key in pipelines_by_mr:
            raise ValueError(f"Duplicate pipeline result for MR {pipeline.mr_key!r}")
        pipelines_by_mr[pipeline.mr_key] = pipeline

    for key, mr in mrs.items():
        if not scope.matches(mr):
            continue
        threads = tuple(_classify_thread(thread, mr.author_id) for thread in threads_by_mr.get(key, ()))
        yield mr, threads, pipelines_by_mr.get(key)


def _contribution(status: str, result: MetricResult) -> _TraceContribution:
    return {
        "status": status,
        "numerator_contribution": result["numerator"],
        "denominator_contribution": result["denominator"],
        "coverage": result["coverage"],
    }


def _trace_rows(
    metric: EffectivenessMetric, observation: _Observation, group_key: GroupKey,
) -> Iterator[EffectivenessTraceRow]:
    mr, threads, pipeline = observation
    context: _TraceContext = {
        "project_id": mr.project_id, "iid": mr.iid, "group_key": group_key,
        "author_id": mr.author_id, "actor_type": mr.actor_category, "role": mr.actor_role,
    }
    if metric in _MR_NUMERATORS:
        result = _mr_metric(metric, {mr.state: 1}, int(mr.release_tag is not None))
        yield {
            **context, **_contribution(mr.state, result), "kind": "mr",
            "created_at": mr.created_at.isoformat(), "release_tag": mr.release_tag,
        }
    elif metric in ("E4", "E5"):
        for item in threads:
            resolved = item.outcome in _RESOLVER_OUTCOMES
            status = "resolved" if resolved else item.outcome
            resolver_status = ("ambiguous" if item.ambiguous else item.outcome) if resolved else None
            result = _thread_metric(metric, {item.outcome: 1})
            yield {
                **context, **_contribution(status, result), "kind": "thread",
                "discussion_id": item.thread.discussion_id, "individual_note": item.thread.individual_note,
                "exclusion_reason": item.exclusion_reason, "resolver_status": resolver_status,
                "resolved_by": item.resolved_by,
                "notes": [
                    {
                        "note_id": note.note_id, "system": note.system, "resolvable": note.resolvable,
                        "resolved": note.resolved, "resolved_by": note.resolved_by,
                    }
                    for note in item.thread.notes
                ],
            }
    else:
        check = _CHECK_METRICS[metric]
        status = _check_status(pipeline, check)
        yield {
            **context, **_contribution(status, _check_metric({status: 1})), "kind": "check",
            "check": check, "has_pipeline": pipeline is not None,
            "run_seq": pipeline.run_seq if pipeline is not None else None,
        }


def _summarize(
    observations: Iterable[_Observation],
    group_by: EffectivenessGroupBy | None,
    trace_metric: EffectivenessMetric | None = None,
) -> tuple[_Counts, list[tuple[GroupKey, _Counts]], list[EffectivenessTraceRow]]:
    if group_by is not None and (not isinstance(group_by, str) or group_by not in _GROUP_KEYS):
        raise ValueError(f"Unknown grouping: {group_by!r}")
    totals = _Counts()
    groups: defaultdict[GroupKey, _Counts] = defaultdict(_Counts)
    rows: list[EffectivenessTraceRow] = []
    group_key = _GROUP_KEYS.get(group_by) if group_by is not None else None
    for observation in observations:
        mr, threads, pipeline = observation
        totals.add(mr, threads, pipeline)
        key = group_key(mr) if group_key is not None else None
        if group_key is not None:
            groups[key].add(mr, threads, pipeline)
        if trace_metric is not None:
            rows.extend(_trace_rows(trace_metric, observation, key))
    return totals, sorted(groups.items(), key=lambda item: (item[0] is None, item[0])), rows


def compute_effectiveness(
    records: Iterable[EffectivenessMR],
    *,
    discussions: Iterable[DiscussionThread] = (),
    pipelines: Iterable[PipelineResult] = (),
    scope: EffectivenessScope = DEFAULT_EFFECTIVENESS_SCOPE,
    group_by: EffectivenessGroupBy | None = None,
) -> EffectivenessReport:
    """Return all eight metrics for the selected MRs and optional groups."""
    observations = _observations(
        records, discussions=discussions, pipelines=pipelines, scope=scope,
    )
    totals, groups, _ = _summarize(observations, group_by)
    return {
        "group_by": group_by,
        "totals": totals.result(),
        "groups": [{"key": key, **counts.result()} for key, counts in groups],
    }


def explain_effectiveness(
    records: Iterable[EffectivenessMR],
    *,
    metric: EffectivenessMetric,
    discussions: Iterable[DiscussionThread] = (),
    pipelines: Iterable[PipelineResult] = (),
    scope: EffectivenessScope = DEFAULT_EFFECTIVENESS_SCOPE,
    group_by: EffectivenessGroupBy | None = None,
) -> EffectivenessTraceReport:
    """Return one metric with the source rows and contributions to its totals and groups."""
    if metric not in EFFECTIVENESS_METRICS:
        raise ValueError(f"Unknown effectiveness metric: {metric!r}")
    observations = _observations(
        records, discussions=discussions, pipelines=pipelines, scope=scope,
    )
    totals, groups, rows = _summarize(observations, group_by, metric)
    return {
        "metric": metric,
        "group_by": group_by,
        "totals": totals.trace_totals(metric),
        "groups": [{"key": key, **counts.trace_totals(metric)} for key, counts in groups],
        "rows": rows,
    }
