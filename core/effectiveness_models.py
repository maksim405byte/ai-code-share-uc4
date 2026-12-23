"""Normalized inputs for FR-4 effectiveness metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from .models import ACTOR_CATEGORIES, MRKey, UNRELEASED, ActorCategory, _as_utc

CheckStatus = Literal["success", "failed", "missing", "not_configured"]
CHECK_STATUSES: tuple[CheckStatus, ...] = ("success", "failed", "missing", "not_configured")


@dataclass(frozen=True)
class EffectivenessMR:
    project_id: int
    iid: int
    state: Literal["opened", "closed", "merged"]
    created_at: datetime
    author_id: int | None = None
    actor_type: str | None = None
    role: str | None = None
    release_tag: str | None = None

    def __post_init__(self) -> None:
        if self.state not in ("opened", "closed", "merged"):
            raise ValueError(f"Unknown MR state: {self.state!r}")
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))
        if self.author_id == 0:
            object.__setattr__(self, "author_id", None)
        if self.release_tag is not None:
            if self.release_tag.strip().lower() in ("", UNRELEASED, "all"):
                raise ValueError("release_tag must be None or a non-blank, non-reserved tag")
            if self.state != "merged":
                raise ValueError("Only a merged MR may have a release_tag")

    @property
    def key(self) -> MRKey:
        return self.project_id, self.iid

    @property
    def actor_category(self) -> ActorCategory:
        if self.author_id is not None and self.actor_type in ACTOR_CATEGORIES:
            return cast(ActorCategory, self.actor_type)
        return "unknown"

    @property
    def actor_role(self) -> str | None:
        return self.role if self.author_id is not None else None


@dataclass(frozen=True)
class DiscussionNote:
    system: bool
    resolvable: bool
    resolved: bool
    resolved_by: int | None = None

    def __post_init__(self) -> None:
        if self.resolved_by == 0:
            object.__setattr__(self, "resolved_by", None)


@dataclass(frozen=True)
class DiscussionThread:
    mr_key: MRKey
    discussion_id: str
    notes: tuple[DiscussionNote, ...]


@dataclass(frozen=True)
class PipelineResult:
    """Effective check statuses from one pipeline selected upstream for an MR."""

    mr_key: MRKey
    lint: CheckStatus = "missing"
    tests: CheckStatus = "missing"
    sast: CheckStatus = "missing"

    def __post_init__(self) -> None:
        for name, status in (("lint", self.lint), ("tests", self.tests), ("sast", self.sast)):
            if status not in CHECK_STATUSES:
                raise ValueError(f"Unknown {name} status: {status!r}")


@dataclass(frozen=True)
class EffectivenessScope:
    created_from: datetime | None = None
    created_to: datetime | None = None
    project_ids: tuple[int, ...] | None = None
    author_ids: tuple[int | None, ...] | None = None
    actor_types: tuple[ActorCategory, ...] | None = None
    roles: tuple[str | None, ...] | None = None

    def __post_init__(self) -> None:
        if self.created_from is not None:
            object.__setattr__(self, "created_from", _as_utc(self.created_from, "created_from"))
        if self.created_to is not None:
            object.__setattr__(self, "created_to", _as_utc(self.created_to, "created_to"))
        if self.created_from is not None and self.created_to is not None:
            if self.created_from > self.created_to:
                raise ValueError("created_from must be at or before created_to")
        if self.author_ids is not None and 0 in self.author_ids:
            author_ids = tuple(None if author_id == 0 else author_id for author_id in self.author_ids)
            object.__setattr__(self, "author_ids", author_ids)
        if self.actor_types is not None and any(
            category not in ACTOR_CATEGORIES for category in self.actor_types
        ):
            raise ValueError("actor_types must contain ai_agent, human or unknown")

    def matches(self, mr: EffectivenessMR) -> bool:
        if self.created_from is not None and mr.created_at < self.created_from:
            return False
        if self.created_to is not None and mr.created_at >= self.created_to:
            return False
        filters = (
            (mr.project_id, self.project_ids),
            (mr.author_id, self.author_ids),
            (mr.actor_category, self.actor_types),
            (mr.actor_role, self.roles),
        )
        return all(allowed is None or value in allowed for value, allowed in filters)
