from datetime import datetime
from typing import Any

from core.effectiveness import compute_effectiveness
from core.effectiveness_models import (
    EffectivenessMR,
    EffectivenessScope,
    DiscussionThread,
    PipelineResult,
)
from core.effectiveness_repository import (
    SQLiteEffectivenessRepository,
    EffectivenessSnapshot,
)
from core.scoring import (
    MetricThreshold,
    ScoringProfile,
    compute_score,
    compare_agent_effectiveness,
    resolve_role_profile,
)


def get_snapshot(db_path: str | None = None) -> EffectivenessSnapshot:
    from api.config import settings
    path = db_path or str(settings.db_path)
    return SQLiteEffectivenessRepository(path).read_snapshot()


def _scope(
    *,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    author_ids: list[int | None] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> EffectivenessScope:
    def _dt(value: str | None) -> datetime | None:
        if value is None:
            return None
        return datetime.fromisoformat(value)

    return EffectivenessScope(
        created_from=_dt(created_from),
        created_to=_dt(created_to),
        project_ids=tuple(project_ids) if project_ids is not None else None,
        author_ids=tuple(author_ids) if author_ids is not None else None,
        actor_types=tuple(actor_types) if actor_types is not None else None,
        roles=tuple(roles) if roles is not None else None,
    )


def get_effectiveness(
    snapshot: EffectivenessSnapshot,
    *,
    group_by: str | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    author_ids: list[int | None] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> dict[str, Any]:
    scope = _scope(
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=author_ids,
        actor_types=actor_types, roles=roles,
    )
    return compute_effectiveness(
        snapshot.mrs,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=scope,
        group_by=group_by,
    )


def _profile_from_request(
    weights: dict[str, float],
    thresholds: dict[str, dict[str, float]] | None = None,
    name: str | None = None,
) -> ScoringProfile:
    threshold_map = {
        k: MetricThreshold(
            min_denominator=int(v.get("min_denominator", 1)),
            min_coverage=float(v.get("min_coverage", 0.0)),
        )
        for k, v in (thresholds or {}).items()
    }
    return ScoringProfile(weights=weights, thresholds=threshold_map, name=name)


def post_score(
    snapshot: EffectivenessSnapshot,
    *,
    weights: dict[str, float],
    thresholds: dict[str, dict[str, float]] | None = None,
    name: str | None = None,
    group_by: str = "actor_type",
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    author_ids: list[int | None] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> dict[str, Any]:
    profile = _profile_from_request(weights, thresholds, name)
    report = get_effectiveness(
        snapshot, group_by=group_by,
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=author_ids,
        actor_types=actor_types, roles=roles,
    )
    # Считаем score для totals и для каждой группы
    totals_score = compute_score(report["totals"], profile=profile)
    groups = []
    for g in report["groups"]:
        groups.append({
            "key": g["key"],
            "score": compute_score(g, profile=profile),
        })
    return {"totals": totals_score, "groups": groups}


def get_actor_profile(
    snapshot: EffectivenessSnapshot,
    *,
    agent_id: int,
    weights: dict[str, float] | None = None,
    thresholds: dict[str, dict[str, float]] | None = None,
    name: str | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> dict[str, Any]:
    if not weights:
        weights = {
            "E1": 20, "E2": 15, "E3": 10, "E4": 15,
            "E5": 15, "E6": 8, "E7": 12, "E8": 5,
        }
    profile = _profile_from_request(weights, thresholds, name)
    scope = _scope(
        created_from=created_from,
        created_to=created_to,
        project_ids=project_ids,
        author_ids=(agent_id,),
        actor_types=actor_types,
        roles=roles,
    )
    report = compute_effectiveness(
        snapshot.mrs,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=scope,
        group_by="author",
    )
    agent_score = compute_score(report["totals"], profile=profile)
    comparison = compare_agent_effectiveness(
        snapshot.mrs,
        agent_id=agent_id,
        profile=profile,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=scope,
    )
    return {
        "agent": {**agent_score, "agent_id": agent_id},
        "comparison": comparison,
    }


def get_explain(
    snapshot: EffectivenessSnapshot,
    *,
    group_by: str | None = None,
    actor_type: str | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    author_ids: list[int | None] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> dict[str, Any]:
    """Детализация: строки MR/тредов/pipeline, вошедшие в срез.

    У2 не добавил explain_effectiveness — собираем строки из snapshot
    с фильтрацией по scope. Это не дублирование формул: формулы — в core,
    здесь только выборка записей для отображения.
    """
    scope = _scope(
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=author_ids,
        actor_types=actor_types, roles=roles,
    )
    mr_index = {(mr.project_id, mr.iid): mr for mr in snapshot.mrs}
    rows = []
    for mr in snapshot.mrs:
        if not _matches(mr, scope):
            continue
        if actor_type is not None and mr.actor_type != actor_type:
            continue
        rows.append({
            "project_id": mr.project_id,
            "iid": mr.iid,
            "state": mr.state,
            "created_at": mr.created_at.isoformat(),
            "author_id": mr.author_id,
            "actor_type": mr.actor_type or "unknown",
            "role": mr.role,
            "release_tag": mr.release_tag,
        })
    return {"rows": rows}


def _matches(mr: EffectivenessMR, scope: EffectivenessScope) -> bool:
    if scope.created_from is not None and mr.created_at < scope.created_from:
        return False
    if scope.created_to is not None and mr.created_at >= scope.created_to:
        return False
    if scope.project_ids is not None and mr.project_id not in scope.project_ids:
        return False
    if scope.author_ids is not None and mr.author_id not in scope.author_ids:
        return False
    if scope.actor_types is not None and (mr.actor_type or "unknown") not in scope.actor_types:
        return False
    if scope.roles is not None and mr.role not in scope.roles:
        return False
    return True