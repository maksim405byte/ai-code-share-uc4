"""Входной контракт данных (contracts/data-contract.v1.md) в виде pydantic-моделей.

Контракт 1.1.0: разделы users, projects, merge_requests, diffs, releases —
обязательные (UC-4). Разделы discussions и pipelines — необязательные
дополнения FR-4/UC-3; если их нет, они считаются пустыми.
"""

from typing import Annotated, Any, Literal

from pydantic import AliasChoices, AwareDatetime, BaseModel, ConfigDict, Field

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
    # id может отсутствовать (пустой author или {"id": null}): MR относится к «неизвестно»
    id: int | None = None
    username: str | None = None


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


class Note(Record):
    """Комментарий внутри обсуждения (FR-4: E4, E5)."""

    id: int
    author: AuthorRef
    body: str
    created_at: AwareDatetime
    system: bool
    resolvable: bool
    resolved: bool
    # id может отсутствовать в users (удалённый или внешний пользователь) —
    # исходное значение сохраняется, тип актора в таком случае unknown.
    resolved_by: AuthorRef | None = None


class Discussion(Record):
    """Тред MR. Связан с MR по mr_iid (как diffs), см. допущение 2 контракта."""

    id: NonEmptyStr
    mr_iid: int
    individual_note: bool
    notes: list[Note]


class Pipeline(Record):
    """Запуск проверок MR. Связан с MR по mr_iid. Поля-статусы валидирует dq_checks."""

    model_config = ConfigDict(
        strict=True, extra="ignore", frozen=True, populate_by_name=True
    )

    mr_iid: int
    status: str
    lint_status: str | None = None
    test_status: str | None = Field(
        default=None, validation_alias=AliasChoices("test_status", "tests_status")
    )
    sast_status: str | None = None


class Dataset(Record):
    users: list[User]
    projects: list[Project]
    merge_requests: list[MergeRequest]
    diffs: list[Diff]
    releases: list[Release]
    # FR-4 / UC-3. Необязательны: датасет UC-4 без них остаётся валидным.
    discussions: list[Discussion] = Field(default_factory=list)
    pipelines: list[Pipeline] = Field(default_factory=list)
