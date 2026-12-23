"""Release details and chronological M1 reports over normalized inputs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from .metrics import compute_share
from .models import ACTOR_CATEGORIES, MRKey, UNRELEASED, NormalizedFileChange, NormalizedMR, NormalizedRelease, ReportContext
from .scopes import ScopeParams, matches_scope


def _report_meta(share_report: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in share_report["meta"].items() if name != "group_by"}


def _mr_detail(mr: NormalizedMR, files: list[NormalizedFileChange]) -> dict[str, Any]:
    return {
        "key": {"project_id": mr.project_id, "iid": mr.iid},
        "title": mr.title,
        "author": {
            "id": mr.author_id, "name": mr.author_name, "actor_type": mr.actor_category, "role": mr.role,
        },
        "added_lines": mr.added_lines,
        "removed_lines": mr.removed_lines,
        "churn_lines": mr.added_lines + mr.removed_lines,
        "files": [
            {
                "file_path": change.file_path,
                "added_lines": change.added_lines,
                "removed_lines": change.removed_lines,
                "churn_lines": change.added_lines + change.removed_lines,
            }
            for change in sorted(files, key=lambda change: change.file_path)
        ],
    }


def build_release_report(
    records: Iterable[NormalizedMR],
    *,
    release_tag: str,
    file_changes: Iterable[NormalizedFileChange],
    scope: ScopeParams = ScopeParams(),
    top_n: int | None = 10,
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Build M1 detail for a tag or unreleased, intersected with the caller's scope."""
    if not isinstance(release_tag, str) or not release_tag:
        raise ValueError("release_tag must be a non-empty string")
    if top_n is not None and (type(top_n) is not int or top_n < 0):
        raise ValueError("top_n must be a non-negative integer or None")
    release_tags = (release_tag,) if scope.release_tags is None or release_tag in scope.release_tags else ()
    release_scope = replace(scope, release_tags=release_tags)
    mrs, changes = tuple(records), tuple(file_changes)
    file_report = compute_share(mrs, scope=release_scope, group_by="file", file_changes=changes, context=context)

    selected = sorted((mr for mr in mrs if matches_scope(mr, release_scope)), key=lambda mr: mr.key)
    selected_keys = {mr.key for mr in selected}
    files_by_mr: defaultdict[MRKey, list[NormalizedFileChange]] = defaultdict(list)
    selected_changes = []
    for change in changes:
        if change.mr_key in selected_keys:
            files_by_mr[change.mr_key].append(change)
            selected_changes.append(change)

    mrs_by_author: defaultdict[int | None, list[NormalizedMR]] = defaultdict(list)
    for mr in selected:
        mrs_by_author[mr.author_id].append(mr)
    authors = compute_share(selected, group_by="author")["groups"]
    for author in authors:
        authored = mrs_by_author[author["key"]]
        author["names"] = sorted({mr.author_name for mr in authored if mr.author_name is not None})
        author["actor_types"] = sorted({mr.actor_category for mr in authored})
        roles = {mr.role for mr in authored}
        author["roles"] = sorted(roles, key=lambda role: (role is None, role))

    ranked_files = sorted(file_report["groups"], key=lambda group: (
        -group["churn_lines"], group["key"]["project_id"], group["key"]["file_path"],
    ))
    return {
        "release_tag": release_tag,
        "meta": _report_meta(file_report),
        "totals": file_report["totals"],
        "breakdowns": {
            "authors": authors,
            "roles": compute_share(selected, group_by="role")["groups"],
            "projects": compute_share(selected, group_by="project")["groups"],
            "project_groups": compute_share(selected, group_by="project_group")["groups"],
            "extensions": compute_share(selected, group_by="extension", file_changes=selected_changes)["groups"],
        },
        "top_files": [
            {"key": group["key"], "churn_lines": group["churn_lines"], "ai_share": group["categories"]["ai_agent"]["share"]}
            for group in ranked_files[:top_n]
        ],
        "merge_requests": [_mr_detail(mr, files_by_mr[mr.key]) for mr in selected],
    }


def build_trend(
    records: Iterable[NormalizedMR],
    releases: Iterable[NormalizedRelease],
    *,
    scope: ScopeParams = ScopeParams(),
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Build dated M1 points and a final undated point from merged MRs."""
    catalog: dict[str, NormalizedRelease] = {}
    for release in releases:
        if release.tag in catalog:
            raise ValueError(f"Duplicate release tag: {release.tag!r}")
        catalog[release.tag] = release

    merged_scope = replace(scope, coverage="merged")
    report = compute_share(records, scope=merged_scope, group_by="release", context=context)
    groups = {group["key"]: group for group in report["groups"] if group["key"] is not None}
    missing_tags = groups.keys() - catalog.keys() - {UNRELEASED}
    if missing_tags:
        raise ValueError(f"Release tags missing from the catalog: {', '.join(sorted(missing_tags))}")
    ordered = sorted(catalog.values(), key=lambda release: (release.released_at, release.tag))
    dated = [
        (release.tag, release.released_at.isoformat())
        for release in ordered
        if merged_scope.release_tags is None or release.tag in merged_scope.release_tags
    ]

    points = []
    previous_ai = None
    for tag, released_at in [*dated, (UNRELEASED, None)]:
        group = groups.get(tag)
        shares = {
            category: None if group is None else group["categories"][category]["share"]
            for category in ACTOR_CATEGORIES
        }
        ai = shares["ai_agent"]
        points.append({
            "release_tag": tag,
            "released_at": released_at,
            "churn_lines": 0 if group is None else group["churn_lines"],
            "mr_count": 0 if group is None else group["mr_count"],
            "shares": shares,
            "ai_delta_pp": None if ai is None or previous_ai is None else ai - previous_ai,
        })
        previous_ai = ai
    return {"meta": _report_meta(report), "points": points}
