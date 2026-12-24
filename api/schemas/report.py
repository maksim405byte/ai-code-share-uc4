from typing import Any, Literal

from pydantic import BaseModel

Actor = Literal["ai_agent", "human", "unknown"]
Measure = Literal["churn", "added", "mr_count"]
Coverage = Literal["all", "merged"]
GroupBy = Literal["project", "author", "role", "extension", "file", "mr"]


class Counts(BaseModel):
    churn_lines: int
    added_lines: int
    mr_count: int


class CategoryCounts(Counts):
    share: float | None


class Totals(Counts):
    categories: dict[Actor, CategoryCounts]


class Group(Counts):
    key: Any
    label: str | None = None
    author: str | None = None
    role: str | None = None
    actor_type: Actor | None = None
    ai: float | None = None
    share_of_slice: float | None = None
    categories: dict[Actor, CategoryCounts] | None = None


class AiShareResponse(BaseModel):
    totals: Totals
    groups: list[Group]


class Point(BaseModel):
    release_tag: str
    released_at: str | None = None
    shares: dict[Actor, float | None]
    ai_delta_pp: float | None
    mr_count: int
    churn_lines: int


class TrendResponse(BaseModel):
    points: list[Point]


class Meta(BaseModel):
    metric_version: str
    contract_version: str | None = None
    dataset_sha256: str | None = None


class Row(BaseModel):
    project_id: int
    iid: int
    file_path: str
    churn_lines: int
    added_lines: int
    actor_type: Actor
    author_id: int | None = None
    role: str | None = None
    extension: str | None = None
    state: str | None = None
    release_tag: str | None = None
    files: list["Row"] | None = None


class ExplainResponse(BaseModel):
    rows: list[Row]