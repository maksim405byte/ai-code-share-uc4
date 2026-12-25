"""Normalized inputs for FR-4 effectiveness metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from .models import ACTOR_CATEGORIES, UNRELEASED, ActorCategory, MRKey, _as_utc

CheckStatus = Literal["success", "failed", "missing", "not_configured"]
CheckStatusInput = CheckStatus | Literal["skipped", "canceled", "running", "pending", "unknown"] | None
CHECK_STATUSES: tuple[CheckStatus, ...] = ("success", "failed", "missing", "not_configured")
_MISSING_STATUSES = (None, "skipped", "canceled", "running", "pending", "unknown")


def _validate_filter(values: tuple | None, name: str, element_types: type | tuple[type, ...]) -> None:
    if values is None:
        return
    if not isinstance(values, tuple):
        raise ValueError(f"{name} must be a tuple or None")  # noqa: TRY004 - FR-4 input contract
    if any(not isinstance(value, element_types) or isinstance(value, bool) for value in values):
        raise ValueError(f"{name} contains an invalid value")


def _validate_mr_key(key: MRKey) -> None:
    if not isinstance(key, tuple) or len(key) != 2 or any(type(value) is not int for value in key):
        raise ValueError("mr_key must be a (project_id, iid) tuple of integers")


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
        for name, value in (("project_id", self.project_id), ("iid", self.iid)):
            if type(value) is not int:
                raise ValueError(f"{name} must be an integer")
        if self.author_id is not None and type(self.author_id) is not int:
            raise ValueError("author_id must be an integer or None")
        for name, value in (("actor_type", self.actor_type), ("role", self.role)):
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{name} must be a string or None")
        if self.state not in ("opened", "closed", "merged"):
            raise ValueError(f"Unknown MR state: {self.state!r}")
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))
        if self.release_tag is not None:
            if not isinstance(self.release_tag, str) or self.release_tag.strip().lower() in ("", UNRELEASED, "all"):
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
    note_id: int | None = None

    def __post_init__(self) -> None:
        if self.resolved_by is not None and type(self.resolved_by) is not int:
            raise ValueError("resolved_by must be an integer or None")
        if self.note_id is not None and type(self.note_id) is not int:
            raise ValueError("note_id must be an integer or None")
        for name, value in (("system", self.system), ("resolvable", self.resolvable), ("resolved", self.resolved)):
            if type(value) is not bool:
                raise ValueError(f"{name} must be a boolean")


@dataclass(frozen=True)
class DiscussionThread:
    mr_key: MRKey
    discussion_id: str
    notes: tuple[DiscussionNote, ...]
    individual_note: bool = False

    def __post_init__(self) -> None:
        _validate_mr_key(self.mr_key)
        if not isinstance(self.discussion_id, str):
            raise ValueError("discussion_id must be a string")  # noqa: TRY004 - FR-4 input contract
        if type(self.individual_note) is not bool:
            raise ValueError("individual_note must be a boolean")
        try:
            notes = tuple(self.notes)
        except TypeError as exc:
            raise ValueError("notes must be an iterable of DiscussionNote") from exc
        if any(not isinstance(note, DiscussionNote) for note in notes) or isinstance(self.notes, (str, bytes)):
            raise ValueError("notes must be an iterable of DiscussionNote")
        object.__setattr__(self, "notes", notes)


@dataclass(frozen=True)
class PipelineResult:
    """Effective check statuses from one pipeline selected upstream for an MR."""

    mr_key: MRKey
    lint: CheckStatusInput = "missing"
    tests: CheckStatusInput = "missing"
    sast: CheckStatusInput = "missing"
    run_seq: int | None = None

    def __post_init__(self) -> None:
        _validate_mr_key(self.mr_key)
        if self.run_seq is not None and (type(self.run_seq) is not int or self.run_seq < 1):
            raise ValueError("run_seq must be a positive integer or None")
        for name, status in (("lint", self.lint), ("tests", self.tests), ("sast", self.sast)):
            if status in _MISSING_STATUSES:
                object.__setattr__(self, name, "missing")
            elif status not in CHECK_STATUSES:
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
        if self.created_from is not None and self.created_to is not None and self.created_from > self.created_to:
            raise ValueError("created_from must be at or before created_to")
        _validate_filter(self.project_ids, "project_ids", int)
        _validate_filter(self.author_ids, "author_ids", (int, type(None)))
        _validate_filter(self.roles, "roles", (str, type(None)))
        _validate_filter(self.actor_types, "actor_types", str)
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


DEFAULT_EFFECTIVENESS_SCOPE = EffectivenessScope()
