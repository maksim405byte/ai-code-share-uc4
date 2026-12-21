"""Filters on normalized MRs and their effective release groups."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .models import MRKey, UNRELEASED, NormalizedMR

Coverage = Literal["merged", "all"]


@dataclass(frozen=True)
class ScopeParams:
    """Combine filters across fields with AND and values within a field with OR.

    A None filter is unrestricted. An empty tuple selects no records.
    """

    coverage: Coverage = "merged"
    release_tags: tuple[str | None, ...] | None = None
    project_ids: tuple[int, ...] | None = None
    group_paths: tuple[str | None, ...] | None = None
    author_ids: tuple[int | None, ...] | None = None
    roles: tuple[str | None, ...] | None = None
    mr_keys: tuple[MRKey, ...] | None = None

    def __post_init__(self) -> None:
        if self.coverage not in ("merged", "all"):
            raise ValueError(f"Unknown coverage: {self.coverage!r}")


def release_bucket(mr: NormalizedMR) -> str | None:
    """Use the tag across projects, with a special bucket for untagged merges."""
    if mr.release_tag is not None:
        return mr.release_tag
    if mr.state == "merged":
        return UNRELEASED
    return None


def matches_scope(mr: NormalizedMR, scope: ScopeParams) -> bool:
    if scope.coverage == "merged" and mr.state != "merged":
        return False
    filters = (
        (release_bucket(mr), scope.release_tags),
        (mr.project_id, scope.project_ids),
        (mr.group_path, scope.group_paths),
        (mr.author_id, scope.author_ids),
        (mr.role, scope.roles),
        (mr.key, scope.mr_keys),
    )
    return all(allowed is None or value in allowed for value, allowed in filters)
