"""Независимый эталон UC-3. Не импортирует production-код etl/ или core/.

Вход: исходный JSON. Гранулярность E4/E5 — discussion thread.
Правила описаны в docs/u5-uc3-validation.md.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import datetime
from math import isfinite

CATEGORIES = ("ai_agent", "human", "unknown")
def _actor_type(user: dict) -> str:
    value = user.get("actor_type")
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if value in CATEGORIES else "unknown"


def _parse_datetime(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def _in_period(value: str, start: str | None, end: str | None) -> bool:
    dt = _parse_datetime(value)

    if start is not None and dt < _parse_datetime(start):
        return False

    return end is None or dt < _parse_datetime(end)


def calculate(data: dict, start: str | None = None, end: str | None = None) -> dict:
    """Рассчитать E1–E8 по когорте MR.created_at в UTC, интервал [start, end)."""
    users = {u["id"]: u for u in data["users"]}
    mrs = {m["iid"]: m for m in data["merge_requests"]}
    if len(mrs) != len(data["merge_requests"]):
        raise ValueError("Исходный формат не позволяет однозначно связать MR по iid")
    pipelines = {}
    for pipeline in data.get("pipelines", []):
        if pipeline["mr_iid"] in pipelines:
            raise ValueError("Обнаружено более одного pipeline на MR; требуется политика агрегации")
        pipelines[pipeline["mr_iid"]] = pipeline

    selected = [
        mr for mr in data["merge_requests"]
        if _in_period(mr["created_at"], start, end)
    ]
    rows = {}
    for mr in selected:
        author_id = mr.get("author", {}).get("id")
        user = users.get(author_id, {})
        actor = _actor_type(user) if user else "unknown"
        rows[mr["iid"]] = {
            "mr": mr, "actor": actor, "author_id": author_id,
            "role": user.get("role"), "username": user.get("username", "unknown"),
            "pipeline": pipelines.get(mr["iid"]),
        }

    # Один discussion = один тред. Исключаются individual_note и треды без
    # разрешаемых пользовательских notes. System notes не являются замечаниями.
    threads_by_mr = defaultdict(list)
    for discussion in data.get("discussions", []):
        iid = discussion["mr_iid"]
        if iid not in rows or discussion.get("individual_note", False):
            continue
        notes = [
            note for note in discussion.get("notes", [])
            if not note.get("system", False) and note.get("resolvable", False)
        ]
        if notes:
            threads_by_mr[iid].append((discussion, notes))

    groups = {category: _empty() for category in CATEGORIES}
    actors = {}
    roles = {}
    projects = {}
    for row in rows.values():
        key = (row["actor"], row["author_id"], row["username"], row["role"])
        actors.setdefault(key, _empty())
        roles.setdefault(row["role"], _empty())
        project_id = row["mr"]["project_id"]
        projects.setdefault(project_id, _empty())
        _add_mr(groups[row["actor"]], row)
        _add_mr(actors[key], row)
        _add_mr(roles[row["role"]], row)
        _add_mr(projects[project_id], row)

    for iid, threads in threads_by_mr.items():
        row = rows[iid]
        targets = (
            groups[row["actor"]],
            actors[(row["actor"], row["author_id"], row["username"], row["role"])],
            roles[row["role"]],
            projects[row["mr"]["project_id"]],
        )
        for target in targets:
            for _discussion, notes in threads:
                target["threads"] += 1
                is_resolved = all(note.get("resolved") is True for note in notes)
                if is_resolved:
                    target["resolved_threads"] += 1
                    resolver_ids = {
                        note.get("resolved_by", {}).get("id")
                        if isinstance(note.get("resolved_by"), dict) else None
                        for note in notes
                    }
                    if resolver_ids == {row["author_id"]} and row["author_id"] is not None:
                        target["self_resolved_threads"] += 1
                else:
                    target["unresolved_threads"] += 1

    # Добавляем группы акторов, у которых нет MR, отдельные группы/роли
    # можно строить из MR; справочник без MR не влияет на показатели.
    return {
        "cohort": {"from": start, "to": end, "basis": "created_at", "interval": "[from,to)"},
        "groups": {category: _finish(groups[category]) for category in CATEGORIES},
        "actors": [
            {"actor_type": k[0], "actor_id": k[1], "username": k[2], "role": k[3], **_finish(v)}
            for k, v in sorted(actors.items(), key=lambda item: (item[0][0], item[0][1] or -1))
        ],
        "roles": [
            {"role": role, **_finish(value)}
            for role, value in sorted(roles.items(), key=lambda item: (item[0] is None, item[0] or ""))
        ],
        "projects": [
            {"project_id": project_id, **_finish(value)}
            for project_id, value in sorted(projects.items())
        ],
        "totals": {
            "merge_requests": len(selected),
            "eligible_threads": sum(v["threads"] for v in groups.values()),
            "excluded_discussions": sum(
                1 for x in data.get("discussions", [])
                if x["mr_iid"] in rows
                and not x.get("individual_note", False)
                and not any(not n.get("system", False) and n.get("resolvable", False)
                            for n in x.get("notes", []))
            ),
            "pipelines": sum(1 for iid in rows if rows[iid]["pipeline"] is not None),
        },
    }


def _empty() -> dict:
    return {
        "mr_total": 0, "merged": 0, "closed": 0, "opened": 0, "release": 0,
        "threads": 0, "resolved_threads": 0, "unresolved_threads": 0,
        "self_resolved_threads": 0,
        "lint_success": 0, "lint_failed": 0, "lint_not_configured": 0, "lint_missing": 0,
        "tests_success": 0, "tests_failed": 0, "tests_not_configured": 0, "tests_missing": 0,
        "sast_success": 0, "sast_failed": 0, "sast_not_configured": 0, "sast_missing": 0,
    }


def _add_mr(target: dict, row: dict) -> None:
    mr = row["mr"]
    target["mr_total"] += 1
    target[mr["state"]] += 1
    if mr.get("release_tag"):
        target["release"] += 1
    pipeline = row["pipeline"]
    for field, prefix in (("lint_status", "lint"), ("test_status", "tests"), ("sast_status", "sast")):
        status = pipeline.get(field) if pipeline else None
        if status in ("success", "failed", "not_configured"):
            target[f"{prefix}_{status}"] += 1
        else:
            target[f"{prefix}_missing"] += 1


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(100.0 * numerator / denominator, 8) if denominator else None


def _finish(raw: dict) -> dict:
    result = dict(raw)
    result["metrics"] = {
        "E1": {"numerator": raw["merged"], "denominator": raw["mr_total"],
               "value": _ratio(raw["merged"], raw["mr_total"])},
        "E2": {"numerator": raw["release"], "denominator": raw["mr_total"],
               "value": _ratio(raw["release"], raw["mr_total"])},
        "E3": {"numerator": raw["closed"], "denominator": raw["mr_total"],
               "value": _ratio(raw["closed"], raw["mr_total"])},
        "E4": {"numerator": raw["unresolved_threads"], "denominator": raw["threads"],
               "value": _ratio(raw["unresolved_threads"], raw["threads"])},
        "E5": {"numerator": raw["self_resolved_threads"], "denominator": raw["resolved_threads"],
               "value": _ratio(raw["self_resolved_threads"], raw["resolved_threads"])},
    }
    for code, prefix in (("E6", "lint"), ("E7", "tests"), ("E8", "sast")):
        numerator = raw[f"{prefix}_success"]
        denominator = numerator + raw[f"{prefix}_failed"]
        result["metrics"][code] = {
            "numerator": numerator, "denominator": denominator,
            "value": _ratio(numerator, denominator),
        }
    return result


# Профиль весов У5 по умолчанию для независимых проверок.
# Не является утверждённым методическим решением: см. docs/score-weight-rationale.md.
# Переопределяется параметром weights.
DEFAULT_WEIGHTS = {"E1": 15, "E2": 10, "E3": 5, "E4": 20, "E5": 20, "E6": 10, "E7": 15, "E8": 5}


def score(group: dict, weights: dict | None = None, *, min_mrs: int = 5,
          min_threads: int = 5, min_check_runs: int = 5) -> dict:
    weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
    if set(weights) - set(group["metrics"]):
        raise ValueError("Неизвестная метрика в весах")
    if any(
        type(w) not in (int, float) or w < 0 or w > sys.float_info.max or not isfinite(w)
        for w in weights.values()
    ):
        raise ValueError("Веса должны быть конечными неотрицательными числами")
    total_weight = sum(weights.values())
    if total_weight <= 0:
        raise ValueError("Сумма весов должна быть больше нуля")
    # Пороги применяются только к метрикам с положительным весом: метрика с
    # нулевым весом не участвует в score и не должна блокировать расчёт.
    mr_weight = sum(weights.get(code, 0) for code in ("E1", "E2", "E3"))
    thread_weight = sum(weights.get(code, 0) for code in ("E4", "E5"))
    if (mr_weight > 0 and group["mr_total"] < min_mrs) or (
        thread_weight > 0 and group["threads"] < min_threads
    ):
        return {"value": None, "reason": "insufficient_sample", "weights": weights}
    for code, prefix in (("E6", "lint"), ("E7", "tests"), ("E8", "sast")):
        if weights.get(code, 0) > 0:
            runs = group[f"{prefix}_success"] + group[f"{prefix}_failed"]
            if runs < min_check_runs:
                return {"value": None, "reason": f"insufficient_{prefix}_runs", "weights": weights}
    if any(weights.get(code, 0) > 0 and group["metrics"][code]["value"] is None
           for code in group["metrics"]):
        return {"value": None, "reason": "positive_weight_metric_without_data", "weights": weights}
    contributions = {}
    for code, metric in group["metrics"].items():
        weight = weights.get(code, 0)
        if weight == 0:
            contributions[code] = 0.0
            continue
        value = metric["value"]
        quality = (100 - value) if code in ("E3", "E4") else value
        contributions[code] = weight * quality / total_weight
    return {"value": round(sum(contributions.values()), 8),
            "contributions": contributions, "weights": weights}
