"""Pure FR-4 effectiveness calculations over a normalized MR snapshot."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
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
from .models import MRKey

EffectivenessGroupBy = Literal["author", "actor_type", "role", "project"]
EffectivenessMetric = Literal["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8"]
EFFECTIVENESS_METRICS: tuple[EffectivenessMetric, ...] = ("E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8")
GroupKey = int | str | None
ThreadOutcome = Literal["excluded", "unresolved", "self", "other", "unknown"]
_CHECK_METRICS: tuple[tuple[str, EffectivenessMetric], ...] = (
    ("lint", "E6"), ("tests", "E7"), ("sast", "E8"),
)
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


def _metric(numerator: int, denominator: int, coverage: dict[str, int]) -> MetricResult:
    return {
        "value": numerator / denominator if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "coverage": coverage,
    }


def _thread_outcome(thread: DiscussionThread, author_id: int | None) -> ThreadOutcome:
    if thread.individual_note:
        return "excluded"
    eligible = [note for note in thread.notes if note.resolvable and not note.system]
    if not eligible:
        return "excluded"
    if any(not note.resolved for note in eligible):
        return "unresolved"
    resolvers = {note.resolved_by for note in eligible}
    if len(resolvers) != 1 or None in resolvers:
        return "unknown"
    return "self" if author_id in resolvers else "other"


@dataclass
class _Counts:
    states: Counter[str] = field(default_factory=Counter)
    released: int = 0
    threads: Counter[ThreadOutcome] = field(default_factory=Counter)
    checks: dict[str, Counter[CheckStatus]] = field(
        default_factory=lambda: {check: Counter() for check, _ in _CHECK_METRICS}
    )

    def add(
        self, mr: EffectivenessMR, threads: Counter[ThreadOutcome], pipeline: PipelineResult,
    ) -> None:
        self.states[mr.state] += 1
        self.released += int(mr.release_tag is not None)
        self.threads.update(threads)
        for check, counts in self.checks.items():
            counts[getattr(pipeline, check)] += 1

    def result(self) -> EffectivenessTotals:
        mr_count = self.states.total()
        mr_coverage = {state: self.states[state] for state in ("opened", "closed", "merged")}
        resolution = {status: self.threads[status] for status in ("self", "other", "unknown")}
        resolved = sum(resolution.values())
        unresolved = self.threads["unresolved"]

        metrics: dict[EffectivenessMetric, MetricResult] = {
            "E1": _metric(self.states["merged"], mr_count, mr_coverage.copy()),
            "E2": _metric(self.released, mr_count, {**mr_coverage, "released": self.released}),
            "E3": _metric(self.states["closed"], mr_count, mr_coverage),
            "E4": _metric(unresolved, unresolved + resolved, {
                "excluded": self.threads["excluded"], "resolved": resolved, "unresolved": unresolved,
            }),
            "E5": _metric(self.threads["self"], resolved, resolution),
        }
        for check, metric in _CHECK_METRICS:
            statuses = self.checks[check]
            coverage = {status: statuses[status] for status in CHECK_STATUSES}
            executed = statuses["success"] + statuses["failed"]
            metrics[metric] = _metric(statuses["success"], executed, coverage)
        return {"mr_count": mr_count, "metrics": metrics}


def _observations(
    records: Iterable[EffectivenessMR],
    *,
    discussions: Iterable[DiscussionThread],
    pipelines: Iterable[PipelineResult],
    scope: EffectivenessScope,
) -> Iterator[tuple[EffectivenessMR, Counter[ThreadOutcome], PipelineResult]]:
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
        outcomes = Counter(
            _thread_outcome(thread, mr.author_id) for thread in threads_by_mr.get(key, ())
        )
        result = pipelines_by_mr.get(key)
        if result is None:
            result = PipelineResult(key)
        yield mr, outcomes, result


def compute_effectiveness(
    records: Iterable[EffectivenessMR],
    *,
    discussions: Iterable[DiscussionThread] = (),
    pipelines: Iterable[PipelineResult] = (),
    scope: EffectivenessScope = DEFAULT_EFFECTIVENESS_SCOPE,
    group_by: EffectivenessGroupBy | None = None,
) -> EffectivenessReport:
    """Return all eight metrics for the selected MRs and optional groups."""
    if group_by is not None and (not isinstance(group_by, str) or group_by not in _GROUP_KEYS):
        raise ValueError(f"Unknown grouping: {group_by!r}")
    totals = _Counts()
    groups: defaultdict[GroupKey, _Counts] = defaultdict(_Counts)
    group_key = _GROUP_KEYS.get(group_by) if group_by is not None else None
    for mr, outcomes, result in _observations(
        records, discussions=discussions, pipelines=pipelines, scope=scope,
    ):
        totals.add(mr, outcomes, result)
        if group_key is not None:
            groups[group_key(mr)].add(mr, outcomes, result)

    sorted_keys = sorted(groups, key=lambda key: (key is None, key))
    return {
        "group_by": group_by,
        "totals": totals.result(),
        "groups": [{"key": key, **groups[key].result()} for key in sorted_keys],
    }
