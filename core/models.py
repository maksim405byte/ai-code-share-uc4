"""Normalized inputs for the UC-4 calculation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

ActorCategory = Literal["ai_agent", "human", "unknown"]
MRKey = tuple[int, int]
FileKey = tuple[int, str]
ACTOR_CATEGORIES: tuple[ActorCategory, ...] = ("ai_agent", "human", "unknown")
UNRELEASED = "unreleased"


def _as_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _validate_line_counts(added_lines: int, removed_lines: int) -> None:
    for name, count in (("added_lines", added_lines), ("removed_lines", removed_lines)):
        if type(count) is not int or count < 0:
            raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True)
class ReportContext:
    """Provenance supplied by the caller for one calculation."""

    contract_version: str
    dataset_sha256: str
    calculated_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.contract_version, str) or not self.contract_version.strip():
            raise ValueError("contract_version must be a non-blank string")
        if not isinstance(self.dataset_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", self.dataset_sha256):
            raise ValueError("dataset_sha256 must contain exactly 64 hexadecimal digits")
        object.__setattr__(self, "dataset_sha256", self.dataset_sha256.lower())
        object.__setattr__(self, "calculated_at", _as_utc(self.calculated_at, "calculated_at"))


@dataclass(frozen=True)
class NormalizedMR:
    """One MR with line counts already aggregated across its diffs."""

    project_id: int
    iid: int
    state: str
    added_lines: int
    removed_lines: int
    actor_type: str | None = None
    release_tag: str | None = None
    group_path: str | None = None
    author_id: int | None = None
    role: str | None = None
    merged_at: datetime | None = None
    title: str | None = None
    author_name: str | None = None
    mr_id: int | None = None

    def __post_init__(self) -> None:
        if self.state not in ("opened", "closed", "merged"):
            raise ValueError(f"Unknown MR state: {self.state!r}; expected opened, closed or merged")
        _validate_line_counts(self.added_lines, self.removed_lines)
        if self.release_tag in ("", UNRELEASED):
            raise ValueError("release_tag must be None or a non-empty, non-reserved tag")
        if self.merged_at is not None:
            object.__setattr__(self, "merged_at", _as_utc(self.merged_at, "merged_at"))

    @property
    def key(self) -> MRKey:
        return self.project_id, self.iid

    @property
    def actor_category(self) -> ActorCategory:
        if self.actor_type == "ai_agent":
            return "ai_agent"
        if self.actor_type == "human":
            return "human"
        return "unknown"


@dataclass(frozen=True)
class NormalizedRelease:
    """A dated release identified by its tag across all projects."""

    tag: str
    released_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.tag, str) or not self.tag or self.tag == UNRELEASED:
            raise ValueError("tag must be a non-empty, non-reserved release tag")
        object.__setattr__(self, "released_at", _as_utc(self.released_at, "released_at"))


@dataclass(frozen=True)
class NormalizedFileChange:
    """One file's line counts within one MR, keyed by project, IID and path."""

    project_id: int
    iid: int
    file_path: str
    added_lines: int
    removed_lines: int

    def __post_init__(self) -> None:
        _validate_line_counts(self.added_lines, self.removed_lines)
        if not isinstance(self.file_path, str) or not self.file_path:
            raise ValueError("file_path must be a non-empty string")

    @property
    def mr_key(self) -> MRKey:
        return self.project_id, self.iid

    @property
    def file_key(self) -> FileKey:
        return self.project_id, self.file_path
