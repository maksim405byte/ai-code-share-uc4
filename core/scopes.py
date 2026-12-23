"""Filters on normalized MRs and their effective release groups."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .models import MRKey, UNRELEASED, NormalizedMR, _as_utc

Coverage = Literal["merged", "all"]


@dataclass(frozen=True)
class ScopeParams:
    """Combine filters across fields with AND and values within a field with OR.

    A None filter is unrestricted. An empty tuple selects no records.
    Merge timestamps are filtered by an inclusive start and exclusive end.
    """

    coverage: Coverage = "merged"
    release_tags: tuple[str | None, ...] | None = None
    project_ids: tuple[int, ...] | None = None
    group_paths: tuple[str | None, ...] | None = None
    author_ids: tuple[int | None, ...] | None = None
    roles: tuple[str | None, ...] | None = None
    mr_keys: tuple[MRKey, ...] | None = None
    merged_from: datetime | None = None
    merged_to: datetime | None = None

    def __post_init__(self) -> None:
        if self.coverage not in ("merged", "all"):
            raise ValueError(f"Unknown coverage: {self.coverage!r}")
        if self.merged_from is not None:
            object.__setattr__(self, "merged_from", _as_utc(self.merged_from, "merged_from"))
        if self.merged_to is not None:
            object.__setattr__(self, "merged_to", _as_utc(self.merged_to, "merged_to"))
        if self.merged_from is not None and self.merged_to is not None:
            if self.merged_from > self.merged_to:
                raise ValueError("merged_from must be at or before merged_to")


def release_bucket(mr: NormalizedMR) -> str | None:
    """Group merged MRs by tag across projects, or by unreleased if untagged."""
    if mr.state != "merged":
        return None
    return mr.release_tag if mr.release_tag is not None else UNRELEASED


def matches_scope(mr: NormalizedMR, scope: ScopeParams) -> bool:
    if scope.coverage == "merged" and mr.state != "merged":
        return False
    if scope.merged_from is not None or scope.merged_to is not None:
        if mr.merged_at is None:
            return False
        if scope.merged_from is not None and mr.merged_at < scope.merged_from:
            return False
        if scope.merged_to is not None and mr.merged_at >= scope.merged_to:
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
