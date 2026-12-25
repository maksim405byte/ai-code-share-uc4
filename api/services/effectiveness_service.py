import math

from datetime import datetime
from typing import Any

from core.effectiveness import compute_effectiveness, explain_effectiveness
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

DEFAULT_WEIGHTS: dict[str, float] = {
    "E1": 15, "E2": 10, "E3": 5, "E4": 20,
    "E5": 20, "E6": 10, "E7": 15, "E8": 5,
}


def get_snapshot(db_path: str | None = None) -> EffectivenessSnapshot:
    from api.config import settings
    path = db_path or str(settings.db_path)
    return SQLiteEffectivenessRepository(path).read_snapshot()


def _dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value)


def _scope(
    *,
    created_from: str | None = None,
    created_to: str | None = None,
    project_ids: list[int] | None = None,
    author_ids: list[int | None] | None = None,
    actor_types: list[str] | None = None,
    roles: list[str | None] | None = None,
) -> EffectivenessScope:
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


def _validate_threshold(metric: str, raw: Any) -> MetricThreshold:
    if not isinstance(raw, dict):
        raise ValueError(f"thresholds[{metric}] must be an object")
    unknown = set(raw) - {"min_denominator", "min_coverage"}
    if unknown:
        raise ValueError(f"thresholds[{metric}] has unknown fields: {sorted(unknown)}")
    min_denominator = raw.get("min_denominator", 1)
    if isinstance(min_denominator, bool) or not isinstance(min_denominator, (int, float)):
        raise ValueError(f"thresholds[{metric}].min_denominator must be a non-negative integer")
    if isinstance(min_denominator, float):
        if not math.isfinite(min_denominator) or not min_denominator.is_integer():
            raise ValueError(f"thresholds[{metric}].min_denominator must be a non-negative integer")
    min_denominator = int(min_denominator)
    if min_denominator < 0:
        raise ValueError(f"thresholds[{metric}].min_denominator must be a non-negative integer")
    min_coverage = raw.get("min_coverage", 0.0)
    if isinstance(min_coverage, bool) or not isinstance(min_coverage, (int, float)):
        raise ValueError(f"thresholds[{metric}].min_coverage must be a number between 0 and 1")
    try:
        min_coverage_f = float(min_coverage)
    except (OverflowError, ValueError):
        raise ValueError(f"thresholds[{metric}].min_coverage must be a finite number between 0 and 1")
    if not math.isfinite(min_coverage_f) or not (0 <= min_coverage_f <= 1):
        raise ValueError(f"thresholds[{metric}].min_coverage must be a finite number between 0 and 1")
    return MetricThreshold(min_denominator=min_denominator, min_coverage=min_coverage_f)


def _profile_from_request(
    weights: dict[str, float] | None,
    thresholds: dict[str, dict[str, float]] | None = None,
    name: str | None = None,
) -> ScoringProfile:
    w = weights if weights else DEFAULT_WEIGHTS
    if thresholds is not None and not isinstance(thresholds, dict):
        raise ValueError("thresholds must be an object")
    threshold_map = {
        k: _validate_threshold(k, v)
        for k, v in (thresholds or {}).items()
    }
    return ScoringProfile(weights=w, thresholds=threshold_map, name=name)


def post_score(
    snapshot: EffectivenessSnapshot,
    *,
    weights: dict[str, float] | None = None,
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
    roles: list[str | None] | None = None,
) -> dict[str, Any]:
    profile = _profile_from_request(weights, thresholds, name)

    # Скоуп для профиля агента — с author_ids=(agent_id,), без actor_types
    agent_scope = _scope(
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=(agent_id,),
        actor_types=None, roles=roles,
    )
    report = compute_effectiveness(
        snapshot.mrs,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=agent_scope,
        group_by="author",
    )
    agent_score = compute_score(report["totals"], profile=profile)

    # Скоуп для сравнения — БЕЗ author_ids и БЕЗ actor_types,
    # чтобы когорты людей/агентов не были пустыми.
    compare_scope = _scope(
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=None,
        actor_types=None, roles=roles,
    )
    comparison = compare_agent_effectiveness(
        snapshot.mrs,
        agent_id=agent_id,
        profile=profile,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=compare_scope,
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
    scope = _scope(
        created_from=created_from, created_to=created_to,
        project_ids=project_ids, author_ids=author_ids,
        actor_types=actor_types, roles=roles,
    )
    selected = [mr for mr in snapshot.mrs if _matches(mr, scope)]
    selected_keys = {(mr.project_id, mr.iid) for mr in selected}
    if actor_type is not None:
        selected = [mr for mr in selected if (mr.actor_type or "unknown") == actor_type]
        selected_keys = {(mr.project_id, mr.iid) for mr in selected}

    # MR-строки
    rows = []
    for mr in selected:
        rows.append({
            "kind": "mr",
            "project_id": mr.project_id,
            "iid": mr.iid,
            "state": mr.state,
            "created_at": mr.created_at.isoformat(),
            "author_id": mr.author_id,
            "actor_type": mr.actor_type or "unknown",
            "role": mr.role,
            "release_tag": mr.release_tag,
        })

    # Треды (для E4–E5)
    threads = []
    for t in snapshot.discussions:
        if t.mr_key not in selected_keys:
            continue
        notes = [
            {
                "system": n.system,
                "resolvable": n.resolvable,
                "resolved": n.resolved,
                "resolved_by": n.resolved_by,
            }
            for n in t.notes
        ]
        threads.append({
            "kind": "thread",
            "project_id": t.mr_key[0],
            "iid": t.mr_key[1],
            "discussion_id": t.discussion_id,
            "individual_note": getattr(t, "individual_note", False),
            "notes": notes,
        })

    # Pipeline (для E6–E8)
    pipelines = []
    for p in snapshot.pipelines:
        if p.mr_key not in selected_keys:
            continue
        pipelines.append({
            "kind": "pipeline",
            "project_id": p.mr_key[0],
            "iid": p.mr_key[1],
            "lint": p.lint,
            "tests": p.tests,
            "sast": p.sast,
        })

    return {
        "rows": rows,
        "threads": threads,
        "pipelines": pipelines,
    }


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

    from core.effectiveness import explain_effectiveness


def get_explain_metric(
    snapshot: EffectivenessSnapshot,
    *,
    metric: str,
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
    return explain_effectiveness(
        snapshot.mrs,
        metric=metric,
        discussions=snapshot.discussions,
        pipelines=snapshot.pipelines,
        scope=scope,
        group_by=group_by,
    )