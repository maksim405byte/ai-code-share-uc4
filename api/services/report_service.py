from datetime import datetime, timezone
from typing import Any

from core.metadata import build_report_run
from core.metrics import compute_share
from core.models import ReportContext
from core.reports import build_trend
from core.repository import RepositorySnapshot
from core.scopes import ScopeParams
from core.trace import explain as core_explain

from api.services.enrich import enrich_groups

_MEASURE_TO_METRIC = {"churn": "M1", "added": "M2", "mr_count": "M3"}


def _scope(
    *, release: str, coverage: str
) -> ScopeParams:
    if release == "all":
        release_tags = None
    elif release == "unreleased":
        release_tags = ("unreleased",)
    else:
        release_tags = (release,)
    return ScopeParams(coverage=coverage, release_tags=release_tags)


def _metric(measure: str) -> str:
    try:
        return _MEASURE_TO_METRIC[measure]
    except KeyError:
        raise ValueError(f"Unknown measure: {measure!r}")


def _meta_from_context(context: ReportContext | None) -> dict[str, Any]:
    if context is None:
        return {"metric_version": "1.0.0", "contract_version": None, "dataset_sha256": None}
    return {
        "metric_version": "1.0.0",
        "contract_version": context.contract_version,
        "dataset_sha256": context.dataset_sha256,
    }


def get_meta(snapshot: RepositorySnapshot) -> dict[str, Any]:
    return _meta_from_context(snapshot.context)


def get_ai_share(
    snapshot: RepositorySnapshot,
    *,
    release: str,
    coverage: str,
    measure: str,
    group_by: str,
    actor_type: str | None = None,
    label: str | None = None,
    author: str | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    metric = _metric(measure)
    scope = _scope(release=release, coverage=coverage)
    result = compute_share(
        snapshot.mrs,
        metric=metric,
        scope=scope,
        group_by=group_by,
        file_changes=snapshot.file_changes,
        context=snapshot.context,
    )
    groups = enrich_groups(
        result["groups"],
        group_by,
        snapshot,
        actor_type=actor_type,
        label=label,
        author=author,
        role=role,
    )
    # Фронт читает g.categories.ai_agent.share как g.ai — уже есть в core.
    # Добавим удобное поле ai = categories.ai_agent.share (фронт его перезапишет из categories, но пусть будет).
    for g in groups:
        cats = g.get("categories") or {}
        g.setdefault("ai", cats.get("ai_agent", {}).get("share"))
    return {"totals": result["totals"], "groups": groups}


def get_trend(snapshot: RepositorySnapshot) -> dict[str, Any]:
    result = build_trend(
        snapshot.mrs, snapshot.releases, scope=ScopeParams(coverage="merged"),
        context=snapshot.context,
    )
    return {"points": result["points"]}


def get_explain(
    snapshot: RepositorySnapshot,
    *,
    release: str,
    coverage: str,
    measure: str,
    actor_type: str | None = None,
    group_by: str | None = None,
    group_key: Any = None,
) -> dict[str, Any]:
    metric = _metric(measure)
    scope = _scope(release=release, coverage=coverage)
    result = core_explain(
        snapshot.mrs,
        file_changes=snapshot.file_changes,
        metric=metric,
        scope=scope,
        group_by=group_by,
        actor_type=actor_type,
        context=snapshot.context,
    )
    rows = _normalize_explain_rows(result["rows"], snapshot, group_by, group_key)
    return {"rows": rows}


def _normalize_explain_rows(
    rows: list[dict[str, Any]],
    snapshot: RepositorySnapshot,
    group_by: str | None,
    group_key: Any,
) -> list[dict[str, Any]]:
    """Приводим строки core к Row из client.ts и фильтруем по group_key."""
    mr_idx = {mr.key: mr for mr in snapshot.mrs}
    out: list[dict[str, Any]] = []
    for r in rows:
        pid = r.get("project_id")
        iid = r.get("iid")
        mr = mr_idx.get((pid, iid)) if pid is not None and iid is not None else None
        file_path = r.get("file_path") or ""
        churn = r.get("churn_lines")
        if churn is None:
            added = r.get("added_lines", 0) or 0
            removed = r.get("removed_lines", 0) or 0
            churn = added + removed
        row = {
            "project_id": pid,
            "iid": iid,
            "file_path": file_path,
            "churn_lines": churn,
            "added_lines": r.get("added_lines", 0) or 0,
            "actor_type": (mr.actor_category if mr else None) or r.get("actor_type") or "unknown",
            "author_id": mr.author_id if mr else r.get("author_id"),
            "role": mr.role if mr else r.get("role"),
            "extension": _extension(file_path),
            "state": mr.state if mr else r.get("state"),
            "release_tag": (mr.release_tag if mr and mr.state == "merged" else None),
        }
        if group_by and group_key is not None:
            gk = r.get("group_key")
            if not _matches_group_key(group_by, gk, group_key):
                continue
        out.append(row)
    return out


def _extension(path: str) -> str | None:
    if not path or "." not in path:
        return None
    return path.rsplit(".", 1)[-1].lower() or None


def _matches_group_key(group_by: str, gk: Any, wanted: Any) -> bool:
    if gk == wanted:
        return True
    if isinstance(gk, dict) and isinstance(wanted, dict):
        return all(gk.get(k) == v for k, v in wanted.items())
    if isinstance(wanted, dict) and group_by in ("mr", "file"):
        return all((gk or {}).get(k) == v for k, v in wanted.items())
    return False
    