"""Входной контракт данных (contracts/data-contract.v1.md) в виде pydantic-моделей.

Разделы discussions и pipelines не описаны намеренно: для UC-4 они не нужны
и игнорируются вместе с прочими лишними полями.
"""

from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

NonEmptyStr = Annotated[str, Field(min_length=1)]


class Record(BaseModel):
    # strict: строка "40" вместо числа 40 считается нарушением контракта
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)


class User(Record):
    id: int
    username: NonEmptyStr
    name: str | None = None
    actor_type: Any = None  # любое значение, нормализуется в etl.classify
    role: str | None = None


class Project(Record):
    id: int
    path: NonEmptyStr
    path_with_namespace: NonEmptyStr
    group_path: str
    parent_id: int | None = None


class AuthorRef(Record):
    id: int | None = None


class MergeRequest(Record):
    id: int
    iid: int
    project_id: int
    author: AuthorRef | None = None  # нет автора: MR относится к «неизвестно»
    title: str
    state: Literal["opened", "closed", "merged"]
    target_branch: NonEmptyStr
    created_at: AwareDatetime  # время без часового пояса не принимается
    updated_at: AwareDatetime
    merged_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    release_tag: NonEmptyStr | None = None
    files: list[NonEmptyStr]

    @property
    def author_id(self) -> int | None:
        return self.author.id if self.author else None


class Diff(Record):
    mr_iid: int
    file_path: NonEmptyStr
    added_lines: int  # отрицательные значения ловит dq_checks, а не схема
    removed_lines: int


class Release(Record):
    id: int
    project_id: int
    tag: NonEmptyStr
    released_at: AwareDatetime


class Dataset(Record):
    users: list[User]
    projects: list[Project]
    merge_requests: list[MergeRequest]
    diffs: list[Diff]
    releases: list[Release]
