import json

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_snapshot
from api.schemas.report import AiShareResponse, ExplainResponse, TrendResponse
from api.services import report_service as svc
from core.repository import RepositorySnapshot

router = APIRouter(tags=["ai-share"])

_MEASURES = {"churn", "added", "mr_count"}
_COVERAGES = {"all", "merged"}
_GROUP_BYS = {"project", "author", "role", "extension", "file", "mr"}


def _validate_common(release: str, coverage: str, measure: str) -> None:
    if coverage not in _COVERAGES:
        raise HTTPException(400, f"coverage must be one of {sorted(_COVERAGES)}")
    if measure not in _MEASURES:
        raise HTTPException(400, f"measure must be one of {sorted(_MEASURES)}")
    if not release:
        raise HTTPException(400, "release must be non-empty")


@router.get("/ai-share", response_model=AiShareResponse)
def ai_share(
    release: str = Query("all"),
    coverage: str = Query("merged"),
    measure: str = Query("churn"),
    group_by: str = Query("project"),
    actor_type: str | None = None,
    label: str | None = None,
    author: str | None = None,
    role: str | None = None,
    snapshot: RepositorySnapshot = Depends(get_snapshot),
):
    _validate_common(release, coverage, measure)
    if group_by not in _GROUP_BYS:
        raise HTTPException(400, f"group_by must be one of {sorted(_GROUP_BYS)}")
    if group_by in ("file", "extension") and measure == "mr_count":
        raise HTTPException(400, "group_by=file|extension недоступен при measure=mr_count")
    try:
        return svc.get_ai_share(
            snapshot,
            release=release, coverage=coverage, measure=measure,
            group_by=group_by, actor_type=actor_type, label=label,
            author=author, role=role,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/ai-share/trend", response_model=TrendResponse)
def trend(snapshot: RepositorySnapshot = Depends(get_snapshot)):
    return svc.get_trend(snapshot)


@router.get("/ai-share/explain", response_model=ExplainResponse)
def explain(
    release: str = Query("all"),
    coverage: str = Query("merged"),
    measure: str = Query("churn"),
    actor_type: str | None = None,
    group_by: str | None = None,
    group_key: str | None = None,
    snapshot: RepositorySnapshot = Depends(get_snapshot),
):
    _validate_common(release, coverage, measure)
    if group_by is not None and group_by not in _GROUP_BYS:
        raise HTTPException(400, f"group_by must be one of {sorted(_GROUP_BYS)}")
    key = None
    if group_key is not None:
        try:
            key = json.loads(group_key)
        except json.JSONDecodeError as e:
            raise HTTPException(400, f"group_key is not valid JSON: {e}")
    try:
        return svc.get_explain(
            snapshot,
            release=release, coverage=coverage, measure=measure,
            actor_type=actor_type, group_by=group_by, group_key=key,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))