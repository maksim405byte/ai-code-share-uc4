from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from .config import NO_RELEASE_LABELS


def normalize_timestamp(value: Any) -> Optional[str]:
    """Normalize ISO-8601 timestamps to UTC format YYYY-MM-DDTHH:MM:SSZ."""
    if value is None:
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return value.strip()
    elif isinstance(value, datetime):
        dt = value
    else:
        return str(value)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_id(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid integer id")
    if isinstance(value, dict):
        value = value.get("id")
        if value is None:
            return None
    return int(value)


def _extract_str_id(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("id")
        if value is None:
            return None
    text = str(value).strip()
    return text or None


def _normalize_release_tag(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("tag") or value.get("name") or value.get("tag_name")
        if value is None:
            return None
    text = str(value).strip()
    if text.lower() in NO_RELEASE_LABELS:
        return None
    return text


def _normalize_check_status(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, str_strip_whitespace=True)


class UserRecord(StrictBaseModel):
    id: int
    username: str = ""
    name: str = ""
    # Kept as str in raw model so dq_checks emits domain error DQ_INVALID_ACTOR_TYPE.
    actor_type: Optional[str] = None
    role: Optional[str] = None

    @field_validator("actor_type", mode="before")
    @classmethod
    def _clean_actor_type(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        text = str(v).strip().lower()
        return text or None


class ProjectRecord(StrictBaseModel):
    id: int
    path: str = Field(
        default="",
        validation_alias=AliasChoices("path", "path_with_namespace", "name"),
    )
    name: Optional[str] = None

    def resolved_path(self) -> str:
        return self.path or self.name or f"project-{self.id}"


class ReleaseRecord(StrictBaseModel):
    id: Optional[int] = None
    tag: str = Field(validation_alias=AliasChoices("tag", "tag_name", "name"))
    released_at: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("released_at", "created_at", "date"),
    )
    description: Optional[str] = None

    @field_validator("released_at", mode="before")
    @classmethod
    def _norm_dt(cls, v: Any) -> Optional[str]:
        return normalize_timestamp(v)


class MergeRequestRecord(StrictBaseModel):
    id: int
    iid: Optional[int] = None
    project_id: int
    author_id: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("author_id", "author"),
    )
    title: str = ""
    state: str = "opened"
    release_tag: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("release_tag", "release"),
    )
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    merged_at: Optional[str] = None
    closed_at: Optional[str] = None
    target_branch: Optional[str] = None
    source_branch: Optional[str] = None
    web_url: Optional[str] = None
    is_draft: bool = False

    @field_validator("author_id", mode="before")
    @classmethod
    def _norm_author(cls, v: Any) -> Optional[int]:
        return _extract_id(v)

    @field_validator("state", mode="before")
    @classmethod
    def _norm_state(cls, v: Any) -> str:
        return str(v or "").strip().lower()

    @field_validator("release_tag", mode="before")
    @classmethod
    def _norm_release(cls, v: Any) -> Optional[str]:
        return _normalize_release_tag(v)

    @field_validator("created_at", "updated_at", "merged_at", "closed_at", mode="before")
    @classmethod
    def _norm_ts(cls, v: Any) -> Optional[str]:
        return normalize_timestamp(v)


class DiffRecord(StrictBaseModel):
    id: Optional[str] = None
    mr_id: int
    file_path: str = Field(
        validation_alias=AliasChoices("file_path", "path", "new_path", "old_path")
    )
    additions: int = Field(
        default=0,
        validation_alias=AliasChoices("additions", "added_lines", "lines_added"),
    )
    deletions: int = Field(
        default=0,
        validation_alias=AliasChoices("deletions", "deleted_lines", "lines_deleted"),
    )
    change_type: Optional[str] = None

    @field_validator("id", mode="before")
    @classmethod
    def _norm_id(cls, v: Any) -> Optional[str]:
        return _extract_str_id(v)


class DiscussionNoteRecord(StrictBaseModel):
    id: str
    discussion_id: Optional[str] = None
    mr_id: Optional[int] = None
    author_id: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("author_id", "author"),
    )
    body: Optional[str] = None
    system: bool = False
    resolvable: bool = False
    resolved: bool = False
    resolved_by_id: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("resolved_by_id", "resolved_by"),
    )
    resolved_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @field_validator("id", "discussion_id", mode="before")
    @classmethod
    def _norm_str_ids(cls, v: Any) -> Optional[str]:
        return _extract_str_id(v)

    @field_validator("author_id", "resolved_by_id", mode="before")
    @classmethod
    def _norm_user_ids(cls, v: Any) -> Optional[int]:
        return _extract_id(v)

    @field_validator("resolved_at", "created_at", "updated_at", mode="before")
    @classmethod
    def _norm_ts(cls, v: Any) -> Optional[str]:
        return normalize_timestamp(v)


class DiscussionRecord(StrictBaseModel):
    id: str
    mr_id: int
    individual_note: bool = False
    resolvable: bool = False
    resolved: bool = False
    resolved_by_id: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("resolved_by_id", "resolved_by"),
    )
    resolved_at: Optional[str] = None
    created_at: Optional[str] = None
    notes: list[DiscussionNoteRecord] = Field(default_factory=list)

    @field_validator("id", mode="before")
    @classmethod
    def _norm_id(cls, v: Any) -> str:
        res = _extract_str_id(v)
        if not res:
            raise ValueError("discussion.id must not be empty")
        return res

    @field_validator("resolved_by_id", mode="before")
    @classmethod
    def _norm_resolved_by(cls, v: Any) -> Optional[int]:
        return _extract_id(v)

    @field_validator("resolved_at", "created_at", mode="before")
    @classmethod
    def _norm_ts(cls, v: Any) -> Optional[str]:
        return normalize_timestamp(v)


class PipelineResultRecord(StrictBaseModel):
    id: Optional[str] = None
    mr_id: int
    pipeline_ref: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("pipeline_ref", "ref"),
    )
    status: str = "unknown"
    lint_status: Optional[str] = None
    tests_status: Optional[str] = None
    sast_status: Optional[str] = None
    duration_seconds: Optional[float] = None
    created_at: Optional[str] = None
    finished_at: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("finished_at", "updated_at"),
    )
    checks: Optional[dict[str, Any]] = None

    @field_validator("id", mode="before")
    @classmethod
    def _norm_id(cls, v: Any) -> Optional[str]:
        return _extract_str_id(v)

    @field_validator("status", mode="before")
    @classmethod
    def _norm_status(cls, v: Any) -> str:
        return str(v or "unknown").strip().lower()

    @field_validator("lint_status", "tests_status", "sast_status", mode="before")
    @classmethod
    def _norm_check(cls, v: Any) -> Optional[str]:
        return _normalize_check_status(v)

    @field_validator("created_at", "finished_at", mode="before")
    @classmethod
    def _norm_ts(cls, v: Any) -> Optional[str]:
        return normalize_timestamp(v)

    def resolved_lint_status(self) -> Optional[str]:
        if self.lint_status is not None:
            return self.lint_status
        if self.checks and "lint" in self.checks:
            return _normalize_check_status(self.checks["lint"])
        return None

    def resolved_tests_status(self) -> Optional[str]:
        if self.tests_status is not None:
            return self.tests_status
        if self.checks and ("tests" in self.checks or "test" in self.checks):
            return _normalize_check_status(self.checks.get("tests") or self.checks.get("test"))
        return None

    def resolved_sast_status(self) -> Optional[str]:
        if self.sast_status is not None:
            return self.sast_status
        if self.checks and "sast" in self.checks:
            return _normalize_check_status(self.checks["sast"])
        return None


class DatasetPayload(StrictBaseModel):
    """Top-level dataset contract v1.1.0 (discussions/pipelines optional for UC-4 compat)."""

    users: list[UserRecord] = Field(default_factory=list)
    projects: list[ProjectRecord] = Field(default_factory=list)
    releases: list[ReleaseRecord] = Field(default_factory=list)
    merge_requests: list[MergeRequestRecord] = Field(default_factory=list)
    diffs: list[DiffRecord] = Field(default_factory=list)
    discussions: Optional[list[DiscussionRecord]] = None
    discussion_notes: Optional[list[DiscussionNoteRecord]] = None
    pipelines: Optional[list[PipelineResultRecord]] = Field(
        default=None,
        validation_alias=AliasChoices("pipelines", "pipeline_results"),
    )

    def flattened_notes(self) -> list[DiscussionNoteRecord]:
        """Collect notes from both nested discussions[].notes and top-level discussion_notes."""
        collected: list[DiscussionNoteRecord] = []
        seen_ids: set[str] = set()

        for disc in self.discussions or []:
            for note in disc.notes:
                copy_note = note.model_copy(
                    update={
                        "discussion_id": note.discussion_id or disc.id,
                        "mr_id": note.mr_id if note.mr_id is not None else disc.mr_id,
                    }
                )
                collected.append(copy_note)
                seen_ids.add(copy_note.id)

        for note in self.discussion_notes or []:
            if note.id not in seen_ids:
                collected.append(note)
                seen_ids.add(note.id)
        return collected
