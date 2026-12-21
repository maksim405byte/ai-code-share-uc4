"""Pure UC-4 share calculation over one normalized record per MR."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any, Literal, Union

from .metadata import _version_metadata
from .models import ACTOR_CATEGORIES, MRKey, ActorCategory, FileKey, NormalizedFileChange, NormalizedMR, ReportContext
from .scopes import ScopeParams, matches_scope, release_bucket

Metric = Literal["M1", "M2", "M3"]
ComparisonMetric = Literal["M1", "M2", "M3", "M4"]
GroupBy = Literal["release", "project", "project_group", "author", "role", "mr", "file", "extension"]
GroupKey = Union[str, int, MRKey, FileKey, None]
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


def _extension(change: NormalizedFileChange) -> str | None:
    suffix = PurePosixPath(change.file_path).suffix
    return suffix[1:].lower() or None


_FILE_GROUP_KEYS: dict[GroupBy, Callable[[NormalizedFileChange], GroupKey]] = {
    "file": lambda change: change.file_key,
    "extension": _extension,
}


@dataclass
class _Counts:
    added_lines: int = 0
    removed_lines: int = 0
    mr_count: int = 0

    def add(self, added_lines: int, removed_lines: int) -> None:
        self.added_lines += added_lines
        self.removed_lines += removed_lines
        self.mr_count += 1

    def result(self, metric: Metric) -> dict[str, int]:
        values = {
            **_line_counts(self.added_lines, self.removed_lines),
            "mr_count": self.mr_count,
        }
        return {**values, "measure_value": values[_MEASURE_FIELDS[metric]]}


@dataclass
class _Breakdown:
    counts: _Counts = field(default_factory=_Counts)
    categories: dict[ActorCategory, _Counts] = field(
        default_factory=lambda: {category: _Counts() for category in ACTOR_CATEGORIES}
    )

    def add(self, category: ActorCategory, added_lines: int, removed_lines: int) -> None:
        self.counts.add(added_lines, removed_lines)
        self.categories[category].add(added_lines, removed_lines)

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


def _line_counts(added_lines: int, removed_lines: int) -> dict[str, int]:
    return {
        "added_lines": added_lines,
        "removed_lines": removed_lines,
        "churn_lines": added_lines + removed_lines,
    }


def _mr_fields(mr: NormalizedMR) -> dict[str, Any]:
    return {
        "project_id": mr.project_id,
        "mr_id": mr.mr_id,
        "iid": mr.iid,
        "actor_type": mr.actor_category,
    }


def _file_change_row(mr: NormalizedMR, change: NormalizedFileChange) -> dict[str, Any]:
    return {
        **_mr_fields(mr),
        "file_path": change.file_path,
        **_line_counts(change.added_lines, change.removed_lines),
    }


def _key_object(key: MRKey) -> dict[str, int]:
    project_id, iid = key
    return {"project_id": project_id, "iid": iid}


def _group_key_object(key: GroupKey) -> GroupKey | dict[str, int | str]:
    if not isinstance(key, tuple):
        return key
    project_id, value = key
    if isinstance(value, str):
        return {"project_id": project_id, "file_path": value}
    return _key_object((project_id, value))


def _add_to_group(
    grouped: dict[GroupKey, _Breakdown],
    key: GroupKey,
    category: ActorCategory,
    added_lines: int,
    removed_lines: int,
) -> None:
    if key not in grouped:
        grouped[key] = _Breakdown()
    grouped[key].add(category, added_lines, removed_lines)


def _index_mrs(records: Iterable[NormalizedMR]) -> dict[MRKey, NormalizedMR]:
    input_mrs: dict[MRKey, NormalizedMR] = {}
    for mr in records:
        if mr.key in input_mrs:
            raise ValueError(f"Duplicate MR key (project_id, iid): {mr.key!r}")
        input_mrs[mr.key] = mr
    return input_mrs


def _index_file_changes(
    records: dict[MRKey, NormalizedMR],
    changes: Iterable[NormalizedFileChange],
) -> dict[MRKey, dict[str, NormalizedFileChange]]:
    files_by_mr: dict[MRKey, dict[str, NormalizedFileChange]] = {}
    for change in changes:
        if change.mr_key not in records:
            raise ValueError(f"File change references unknown MR key: {change.mr_key!r}")
        files = files_by_mr.setdefault(change.mr_key, {})
        if change.file_path in files:
            raise ValueError(
                f"Duplicate file change for MR {change.mr_key!r}, path {change.file_path!r}"
            )
        files[change.file_path] = change

    for key, mr in records.items():
        files = files_by_mr.get(key, {})
        actual = (
            sum(change.added_lines for change in files.values()),
            sum(change.removed_lines for change in files.values()),
        )
        expected = (mr.added_lines, mr.removed_lines)
        if actual != expected:
            raise ValueError(
                f"File line totals for MR {key!r} differ from MR totals (added, removed): "
                f"files={actual}, MR={expected}"
            )
    return files_by_mr


def _group_file_changes(
    selected: Iterable[NormalizedMR],
    files_by_mr: dict[MRKey, dict[str, NormalizedFileChange]],
    group_key: Callable[[NormalizedFileChange], GroupKey],
) -> dict[GroupKey, _Breakdown]:
    grouped: dict[GroupKey, _Breakdown] = {}
    for mr in selected:
        # Count this MR once per group even if it touched multiple files of an extension.
        lines_by_group: dict[GroupKey, tuple[int, int]] = {}
        for change in files_by_mr.get(mr.key, {}).values():
            bucket = group_key(change)
            added, removed = lines_by_group.get(bucket, (0, 0))
            lines_by_group[bucket] = added + change.added_lines, removed + change.removed_lines
        for bucket, (added, removed) in lines_by_group.items():
            _add_to_group(grouped, bucket, mr.actor_category, added, removed)
    return grouped


def _scope_object(scope: ScopeParams) -> dict[str, Any]:
    result: dict[str, Any] = {"coverage": scope.coverage}
    for name in ("release_tags", "project_ids", "group_paths", "author_ids", "roles"):
        values = getattr(scope, name)
        result[name] = None if values is None else list(values)
    result["mr_keys"] = (
        None if scope.mr_keys is None else [_key_object(key) for key in scope.mr_keys]
    )
    if scope.merged_from is not None:
        result["merged_from"] = scope.merged_from.isoformat()
    if scope.merged_to is not None:
        result["merged_to"] = scope.merged_to.isoformat()
    return result


def _share_meta(
    metric: Metric, scope: ScopeParams, group_by: GroupBy | None, context: ReportContext | None,
) -> dict[str, Any]:
    return {
        **_version_metadata(context),
        "metric": metric,
        "measure": _MEASURES[metric],
        "scope": _scope_object(scope),
        "group_by": group_by,
    }


def _resolve_grouping(
    metric: Metric, group_by: GroupBy | None, *, has_file_changes: bool
) -> tuple[Callable[[NormalizedMR], GroupKey] | None, Callable[[NormalizedFileChange], GroupKey] | None]:
    if metric not in _MEASURES:
        raise ValueError(f"Unknown metric: {metric!r}")
    if group_by is not None and group_by not in _GROUP_KEYS and group_by not in _FILE_GROUP_KEYS:
        raise ValueError(f"Unknown grouping: {group_by!r}")

    group_key = _GROUP_KEYS.get(group_by) if group_by is not None else None
    file_group_key = _FILE_GROUP_KEYS.get(group_by) if group_by is not None else None
    if file_group_key is not None:
        if metric == "M3":
            raise ValueError(f"M3 does not support grouping by {group_by}")
        if not has_file_changes:
            raise ValueError(f"file_changes is required for grouping by {group_by}")
    return group_key, file_group_key


def compute_share(
    records: Iterable[NormalizedMR],
    *,
    metric: Metric = "M1",
    scope: ScopeParams = ScopeParams(),
    group_by: GroupBy | None = None,
    file_changes: Iterable[NormalizedFileChange] | None = None,
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Return a JSON-ready report from unique MRs and optional file changes.

    File and extension grouping require file changes for the entire input.
    Supplied changes are validated against all input MRs before returning a report.
    """
    group_key, file_group_key = _resolve_grouping(metric, group_by, has_file_changes=file_changes is not None)
    input_mrs = _index_mrs(records)
    selected = [mr for mr in input_mrs.values() if matches_scope(mr, scope)]
    totals = _Breakdown()
    grouped: dict[GroupKey, _Breakdown] = {}
    for mr in selected:
        totals.add(mr.actor_category, mr.added_lines, mr.removed_lines)
        if group_key is not None:
            _add_to_group(grouped, group_key(mr), mr.actor_category, mr.added_lines, mr.removed_lines)

    if file_changes is not None:
        files_by_mr = _index_file_changes(input_mrs, file_changes)
        if file_group_key is not None:
            grouped = _group_file_changes(selected, files_by_mr, file_group_key)

    total_result = totals.result(metric)
    groups = []
    for key in sorted(grouped, key=lambda value: (value is None, value)):
        group_result = grouped[key].result(metric)
        groups.append({
            "key": _group_key_object(key),
            **group_result,
            "share_of_slice": _percent(group_result["measure_value"], total_result["measure_value"]),
        })

    return {
        "meta": _share_meta(metric, scope, group_by, context),
        "totals": total_result,
        "groups": groups,
        "trace": {"input_mr_count": len(input_mrs), "selected_mr_count": total_result["mr_count"]},
    }


def compute_file_share(
    records: Iterable[NormalizedMR],
    *,
    file_changes: Iterable[NormalizedFileChange],
    scope: ScopeParams = ScopeParams(),
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Count unique files and their overlapping coverage by actor category.

    Draft rule: only files with positive selected churn enter the denominator.
    A category touches a file only through its own positive churn.
    """
    input_mrs = _index_mrs(records)
    files_by_mr = _index_file_changes(input_mrs, file_changes)
    file_rows: defaultdict[FileKey, list[dict[str, Any]]] = defaultdict(list)
    for key, mr in sorted(input_mrs.items()):
        if matches_scope(mr, scope):
            for change in files_by_mr.get(key, {}).values():
                file_rows[change.file_key].append(_file_change_row(mr, change))

    by_actor: Counter[ActorCategory] = Counter()
    combinations: Counter[tuple[ActorCategory, ...]] = Counter()
    files = []
    for (project_id, path), rows in sorted(file_rows.items()):
        touched = {row["actor_type"] for row in rows if row["churn_lines"] > 0}
        if not touched:
            continue
        actors = tuple(category for category in ACTOR_CATEGORIES if category in touched)
        by_actor.update(actors)
        combinations[actors] += 1
        files.append({
            "key": {"project_id": project_id, "file_path": path},
            "actor_types": list(actors),
            "changes": rows,
        })

    file_count = len(files)
    return {
        "meta": {
            **_version_metadata(context),
            "metric": "M4",
            "measure": "unique_files",
            "scope": _scope_object(scope),
        },
        "file_count": file_count,
        "categories": {
            category: {"file_count": by_actor[category], "share": _percent(by_actor[category], file_count)}
            for category in ACTOR_CATEGORIES
        },
        "combinations": [
            {"actor_types": list(actors), "file_count": count, "share": _percent(count, file_count)}
            for actors, count in sorted(combinations.items())
        ],
        "mixed_file_count": sum(count for actors, count in combinations.items() if len(actors) > 1),
        "files": files,
    }


def compare_coverage(
    records: Iterable[NormalizedMR],
    *,
    metric: ComparisonMetric = "M1",
    scope: ScopeParams = ScopeParams(),
    group_by: GroupBy | None = None,
    file_changes: Iterable[NormalizedFileChange] | None = None,
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Return reports for both coverages with every other calculation parameter held fixed."""
    mrs = tuple(records)
    changes = None if file_changes is None else tuple(file_changes)
    merged = replace(scope, coverage="merged")
    all_mrs = replace(scope, coverage="all")
    if metric == "M4":
        if group_by is not None:
            raise ValueError("M4 does not support group_by")
        if changes is None:
            raise ValueError("file_changes is required for M4")
        return {
            "merged": compute_file_share(mrs, scope=merged, file_changes=changes, context=context),
            "all": compute_file_share(mrs, scope=all_mrs, file_changes=changes, context=context),
        }
    return {
        "merged": compute_share(mrs, metric=metric, scope=merged, group_by=group_by, file_changes=changes, context=context),
        "all": compute_share(mrs, metric=metric, scope=all_mrs, group_by=group_by, file_changes=changes, context=context),
    }
