"""Normalized inputs for the UC-4 calculation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ActorCategory = Literal["ai_agent", "human", "unknown"]
MRKey = tuple[int, int]
FileKey = tuple[int, str]
ACTOR_CATEGORIES: tuple[ActorCategory, ...] = ("ai_agent", "human", "unknown")
UNRELEASED = "unreleased"


def _validate_line_counts(added_lines: int, removed_lines: int) -> None:
    for name, count in (("added_lines", added_lines), ("removed_lines", removed_lines)):
        if type(count) is not int or count < 0:
            raise ValueError(f"{name} must be a non-negative integer")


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

    def __post_init__(self) -> None:
        _validate_line_counts(self.added_lines, self.removed_lines)
        if self.release_tag in ("", UNRELEASED):
            raise ValueError("release_tag must be None or a non-empty, non-reserved tag")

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
