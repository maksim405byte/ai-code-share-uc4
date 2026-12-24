from collections import defaultdict
from typing import Any

from core.models import NormalizedMR
from core.repository import RepositorySnapshot


def build_author_index(snapshot: RepositorySnapshot) -> dict[int, dict[str, Any]]:
    """author_id -> {label, role, actor_type}."""
    idx: dict[int, dict[str, Any]] = {}
    for mr in snapshot.mrs:
        if mr.author_id is None:
            continue
        entry = idx.setdefault(
            mr.author_id,
            {"label": None, "role": None, "actor_type": None},
        )
        if entry["label"] is None and mr.author_name:
            entry["label"] = mr.author_name
        if entry["role"] is None and mr.role is not None:
            entry["role"] = mr.role
        if entry["actor_type"] is None:
            entry["actor_type"] = mr.actor_category
    return idx


def build_mr_index(snapshot: RepositorySnapshot) -> dict[tuple[int, int], NormalizedMR]:
    return {mr.key: mr for mr in snapshot.mrs}


def build_project_index(snapshot: RepositorySnapshot) -> dict[int, str]:
    idx: dict[int, str] = {}
    for mr in snapshot.mrs:
        if mr.group_path and mr.project_id not in idx:
            idx[mr.project_id] = mr.group_path
    return idx


def enrich_groups(
    groups: list[dict[str, Any]],
    group_by: str,
    snapshot: RepositorySnapshot,
    *,
    actor_type: str | None = None,
    label: str | None = None,
    author: str | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    """Добавляет label / author / role / actor_type к группам core."""
    author_idx = build_author_index(snapshot)
    mr_idx = build_mr_index(snapshot)
    project_idx = build_project_index(snapshot)

    for g in groups:
        key = g.get("key")
        if group_by == "author":
            info = author_idx.get(key, {}) if isinstance(key, int) else {}
            g.setdefault("label", info.get("label") or f"author:{key}")
            g.setdefault("role", info.get("role"))
            g.setdefault("actor_type", info.get("actor_type"))
        elif group_by == "mr":
            if isinstance(key, dict):
                mr = mr_idx.get((key.get("project_id"), key.get("iid")))
                if mr is not None:
                    g.setdefault("label", mr.title or f"!{mr.iid}")
                    g.setdefault("author", mr.author_name)
                    g.setdefault("actor_type", mr.actor_category)
                    g.setdefault("role", mr.role)
        elif group_by == "project":
            if isinstance(key, int):
                g.setdefault("label", project_idx.get(key, str(key)))
        elif group_by == "role":
            g.setdefault("label", key)
        elif group_by == "extension":
            g.setdefault("label", key)
        elif group_by == "file":
            if isinstance(key, dict):
                g.setdefault("label", key.get("file_path"))
    return groups