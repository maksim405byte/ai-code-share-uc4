import json

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_effectiveness_snapshot
from api.schemas.effectiveness import (
    EffectivenessReport,
    ScoreRequest,
)
from api.services import effectiveness_service as svc
from core.effectiveness_repository import EffectivenessSnapshot

router = APIRouter(tags=["effectiveness"])

_GROUP_BYS = {"author", "actor_type", "role", "project"}


def _validate_group_by(group_by: str | None) -> None:
    if group_by is not None and group_by not in _GROUP_BYS:
        raise HTTPException(400, f"group_by must be one of {sorted(_GROUP_BYS)}")


def _parse_weights(raw: str | None) -> dict[str, float]:
    if raw is None:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"weights is not valid JSON: {e}")
    if not isinstance(data, dict):
        raise HTTPException(400, "weights must be a JSON object")
    return data


def _parse_thresholds(raw: str | None) -> dict[str, dict[str, float]]:
    if raw is None:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"thresholds is not valid JSON: {e}")
    if not isinstance(data, dict):
        raise HTTPException(400, "thresholds must be a JSON object")
    return data

def _ensure_agent_exists(snapshot: EffectivenessSnapshot, agent_id: int) -> None:
    """Проверить, что агент существует и является AI-агентом.

    404 — агент не найден (нет ни одного MR с таким author_id).
    422 — агент найден, но его тип не ai_agent.
    """
    agent_mrs = [mr for mr in snapshot.mrs if mr.author_id == agent_id]
    if not agent_mrs:
        raise HTTPException(404, f"agent {agent_id} not found")
    if all(mr.actor_category != "ai_agent" for mr in agent_mrs):
        raise HTTPException(
            422,
            f"agent {agent_id} is not an ai_agent (type={agent_mrs[0].actor_category})",
        )


@router.get("/effectiveness", response_model=EffectivenessReport)
def effectiveness(
    group_by: str | None = Query(None),
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = Query(None),
    author_ids: list[int | None] | None = Query(None),
    actor_types: list[str] | None = Query(None),
    roles: list[str | None] | None = Query(None),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    _validate_group_by(group_by)
    try:
        return svc.get_effectiveness(
            snapshot, group_by=group_by,
            created_from=created_from, created_to=created_to,
            project_ids=project_ids, author_ids=author_ids,
            actor_types=actor_types, roles=roles,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/effectiveness/actors/{agent_id}", response_model=dict)
def actor_profile(
    agent_id: int,
    weights: str | None = Query(None, description="JSON weights, например {\"E1\":20,...}"),
    thresholds: str | None = Query(None, description="JSON thresholds, например {\"E1\":{\"min_denominator\":5}}"),
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = Query(None),
    roles: list[str | None] | None = Query(None),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    _ensure_agent_exists(snapshot, agent_id)
    w = _parse_weights(weights)
    t = _parse_thresholds(thresholds)
    try:
        return svc.get_actor_profile(
            snapshot, agent_id=agent_id, weights=w, thresholds=t,
            created_from=created_from, created_to=created_to,
            project_ids=project_ids, roles=roles,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

@router.post("/effectiveness/score", response_model=dict)
def score(
    body: ScoreRequest,
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    try:
        return svc.post_score(
            snapshot,
            weights=body.weights,
            thresholds=body.thresholds,
            name=body.name,
            group_by=body.group_by,
            created_from=body.created_from,
            created_to=body.created_to,
            project_ids=body.project_ids,
            author_ids=body.author_ids,
            actor_types=body.actor_types,
            roles=body.roles,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/effectiveness/explain", response_model=dict)
def explain(
    group_by: str | None = Query(None),
    actor_type: str | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = Query(None),
    author_ids: list[int | None] | None = Query(None),
    actor_types: list[str] | None = Query(None),
    roles: list[str | None] | None = Query(None),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    _validate_group_by(group_by)
    try:
        return svc.get_explain(
            snapshot, group_by=group_by, actor_type=actor_type,
            created_from=created_from, created_to=created_to,
            project_ids=project_ids, author_ids=author_ids,
            actor_types=actor_types, roles=roles,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/effectiveness/explain/metric/{metric}", response_model=dict)
def explain_metric(
    metric: str,
    group_by: str | None = Query(None),
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = Query(None),
    author_ids: list[int | None] | None = Query(None),
    actor_types: list[str] | None = Query(None),
    roles: list[str | None] | None = Query(None),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    _validate_group_by(group_by)
    try:
        return svc.get_explain_metric(
            snapshot, metric=metric, group_by=group_by,
            created_from=created_from, created_to=created_to,
            project_ids=project_ids, author_ids=author_ids,
            actor_types=actor_types, roles=roles,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))