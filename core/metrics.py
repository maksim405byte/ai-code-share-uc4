"""Pure UC-4 share calculation over one normalized record per MR."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, Union

from .models import ACTOR_CATEGORIES, MRKey, ActorCategory, NormalizedMR
from .scopes import ScopeParams, matches_scope, release_bucket

Metric = Literal["M1", "M2", "M3"]
GroupBy = Literal["release", "project", "project_group", "author", "role", "mr"]
GroupKey = Union[str, int, MRKey, None]
METRIC_VERSION = "1.0.0"
CONTRACT_VERSION = "0.1.0"

_MEASURES = {"M1": "churn", "M2": "added", "M3": "mr_count"}
_MEASURE_FIELDS = {"M1": "churn_lines", "M2": "added_lines", "M3": "mr_count"}
_GROUP_KEYS: dict[GroupBy, Callable[[NormalizedMR], GroupKey]] = {
    "release": release_bucket,
    "project": lambda mr: mr.project_id,
    "project_group": lambda mr: mr.group_path,
    "author": lambda mr: mr.author_id,
    "role": lambda mr: mr.role,
    "mr": lambda mr: mr.key,
}


@dataclass
class _Counts:
    added_lines: int = 0
    removed_lines: int = 0
    mr_count: int = 0

    def add(self, mr: NormalizedMR) -> None:
        self.added_lines += mr.added_lines
        self.removed_lines += mr.removed_lines
        self.mr_count += 1

    def result(self, metric: Metric) -> dict[str, int]:
        values = {
            "added_lines": self.added_lines,
            "removed_lines": self.removed_lines,
            "churn_lines": self.added_lines + self.removed_lines,
            "mr_count": self.mr_count,
        }
        return {**values, "measure_value": values[_MEASURE_FIELDS[metric]]}


@dataclass
class _Breakdown:
    counts: _Counts = field(default_factory=_Counts)
    categories: dict[ActorCategory, _Counts] = field(
        default_factory=lambda: {category: _Counts() for category in ACTOR_CATEGORIES}
    )

    def add(self, mr: NormalizedMR) -> None:
        self.counts.add(mr)
        self.categories[mr.actor_category].add(mr)

    def result(self, metric: Metric) -> dict[str, Any]:
        values = self.counts.result(metric)
        categories = {}
        for category, counts in self.categories.items():
            amounts = counts.result(metric)
            categories[category] = {
                **amounts,
                "share": _percent(amounts["measure_value"], values["measure_value"]),
            }
        return {**values, "categories": categories}


def _percent(part: int, whole: int) -> float | None:
    return 100 * part / whole if whole else None


def _key_object(key: MRKey) -> dict[str, int]:
    project_id, iid = key
    return {"project_id": project_id, "iid": iid}


def _scope_object(scope: ScopeParams) -> dict[str, Any]:
    result: dict[str, Any] = {"coverage": scope.coverage}
    for name in ("release_tags", "project_ids", "group_paths", "author_ids", "roles"):
        values = getattr(scope, name)
        result[name] = None if values is None else list(values)
    result["mr_keys"] = (
        None if scope.mr_keys is None else [_key_object(key) for key in scope.mr_keys]
    )
    return result


def compute_share(
    records: Iterable[NormalizedMR],
    *,
    metric: Metric = "M1",
    scope: ScopeParams = ScopeParams(),
    group_by: GroupBy | None = None,
) -> dict[str, Any]:
    """Return a JSON-ready report. Duplicate MR keys anywhere in the input are errors."""
    if metric not in _MEASURES:
        raise ValueError(f"Unknown metric: {metric!r}")
    if group_by is not None and group_by not in _GROUP_KEYS:
        raise ValueError(f"Unknown grouping: {group_by!r}")

    group_key = None if group_by is None else _GROUP_KEYS[group_by]
    seen: set[MRKey] = set()
    totals = _Breakdown()
    grouped: dict[GroupKey, _Breakdown] = {}
    for mr in records:
        if mr.key in seen:
            raise ValueError(f"Duplicate MR key (project_id, iid): {mr.key!r}")
        seen.add(mr.key)
        if not matches_scope(mr, scope):
            continue
        totals.add(mr)
        if group_key is not None:
            key = group_key(mr)
            if key not in grouped:
                grouped[key] = _Breakdown()
            grouped[key].add(mr)

    total_result = totals.result(metric)
    groups = []
    for key in sorted(grouped, key=lambda value: (value is None, value)):
        group_result = grouped[key].result(metric)
        groups.append({
            "key": _key_object(key) if isinstance(key, tuple) else key,
            **group_result,
            "share_of_slice": _percent(group_result["measure_value"], total_result["measure_value"]),
        })

    return {
        "meta": {
            "metric_version": METRIC_VERSION,
            "contract_version": CONTRACT_VERSION,
            "metric": metric,
            "measure": _MEASURES[metric],
            "scope": _scope_object(scope),
            "group_by": group_by,
        },
        "totals": total_result,
        "groups": groups,
        "trace": {"input_mr_count": len(seen), "selected_mr_count": total_result["mr_count"]},
    }
