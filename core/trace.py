"""Source rows and exact numerators and denominators for M1, M2 and M3."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from .metrics import (
    _MEASURE_FIELDS,
    GroupBy,
    GroupKey,
    Metric,
    _file_change_row,
    _group_key_object,
    _index_file_changes,
    _index_mrs,
    _line_counts,
    _mr_fields,
    _percent,
    _resolve_grouping,
    _share_meta,
)
from .models import ACTOR_CATEGORIES, ActorCategory, NormalizedFileChange, NormalizedMR, ReportContext
from .scopes import ScopeParams, matches_scope


def _ratio(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "share": _percent(numerator, denominator),
    }


def explain(
    records: Iterable[NormalizedMR],
    *,
    file_changes: Iterable[NormalizedFileChange],
    metric: Metric = "M1",
    scope: ScopeParams = ScopeParams(),
    group_by: GroupBy | None = None,
    actor_type: ActorCategory | None = None,
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Return source rows for the selected category and denominators for all categories.

    With no category selection, all source rows are returned and the numerator
    equals the denominator. Each row carries its group key when grouped.
    """
    group_key, file_group_key = _resolve_grouping(metric, group_by, has_file_changes=True)
    if actor_type is not None and actor_type not in ACTOR_CATEGORIES:
        raise ValueError(f"Unknown actor_type: {actor_type!r}")

    input_mrs = _index_mrs(records)
    files_by_mr = _index_file_changes(input_mrs, file_changes)
    numerators: Counter[GroupKey] = Counter()
    denominators: Counter[GroupKey] = Counter()
    rows = []
    for key, mr in sorted(input_mrs.items()):
        if not matches_scope(mr, scope):
            continue
        files = sorted(files_by_mr.get(key, {}).values(), key=lambda change: change.file_path)
        mr_group = None if group_key is None else group_key(mr)
        if group_key is not None:
            denominators[mr_group] += 0
        if metric == "M3":
            entries = [(mr_group, 1, {
                **_mr_fields(mr),
                **_line_counts(mr.added_lines, mr.removed_lines),
                "files": [
                    {"file_path": file.file_path, **_line_counts(file.added_lines, file.removed_lines)}
                    for file in files
                ],
            })]
        else:
            entries = []
            for change in files:
                row = _file_change_row(mr, change)
                bucket = mr_group if file_group_key is None else file_group_key(change)
                entries.append((bucket, row[_MEASURE_FIELDS[metric]], row))

        selected = actor_type is None or actor_type == mr.actor_category
        for bucket, contribution, row in entries:
            denominators[bucket] += contribution
            if selected:
                numerators[bucket] += contribution
                rows.append({**row, "contribution": contribution, "group_key": _group_key_object(bucket)})

    return {
        "meta": _share_meta(metric, scope, group_by, context),
        "actor_type": actor_type,
        **_ratio(sum(numerators.values()), sum(denominators.values())),
        "groups": [
            {"key": _group_key_object(key), **_ratio(numerators[key], denominators[key])}
            for key in sorted(denominators, key=lambda value: (value is None, value))
        ] if group_by is not None else [],
        "rows": rows,
    }
