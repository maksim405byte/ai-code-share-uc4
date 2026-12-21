"""Normalized inputs for the UC-4 calculation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ActorCategory = Literal["ai_agent", "human", "unknown"]
MRKey = tuple[int, int]
ACTOR_CATEGORIES: tuple[ActorCategory, ...] = ("ai_agent", "human", "unknown")
UNRELEASED = "unreleased"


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
        for field_name in ("added_lines", "removed_lines"):
            count = getattr(self, field_name)
            if type(count) is not int or count < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")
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
