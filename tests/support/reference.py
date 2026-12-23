"""Независимый эталон UC-4: считает прямо по исходному JSON.

Здесь намеренно НЕТ импортов из etl/ и core/: эталон и система не должны разделять код.
Правила взяты из contracts/data-contract.v1.md (разделы 3 и 4).
Менять эталон можно только вслед за контрактом, а не чтобы "позеленел тест".
"""

from collections import defaultdict
from fractions import Fraction

CATEGORIES = ("ai_agent", "human", "unknown")
UNRELEASED = "unreleased"


def actor_type(user: dict) -> str:
    raw = user.get("actor_type")
    value = raw.strip().lower() if isinstance(raw, str) else None
    return value if value in CATEGORIES else "unknown"


def mr_rows(data: dict) -> list[dict]:
    types = {u["id"]: actor_type(u) for u in data["users"]}
    lines: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for diff in data["diffs"]:
        lines[diff["mr_iid"]][0] += diff["added_lines"]
        lines[diff["mr_iid"]][1] += diff["removed_lines"]
    return [
        {
            "iid": mr["iid"],
            "project_id": mr["project_id"],
            "state": mr["state"],
            "release": mr.get("release_tag") or UNRELEASED,
            "actor": types[mr["author"]["id"]],
            "M1": sum(lines[mr["iid"]]),
            "M2": lines[mr["iid"]][0],
            "M3": 1,
        }
        for mr in data["merge_requests"]
    ]


def totals(rows: list[dict], metric: str = "M1", release: str | None = None,
           coverage: str = "merged") -> dict[str, int]:
    result = dict.fromkeys(CATEGORIES, 0)
    for row in rows:
        if coverage == "merged" and row["state"] != "merged":
            continue
        if release is not None and (row["state"] != "merged" or row["release"] != release):
            continue
        result[row["actor"]] += row[metric]
    return result


def shares(amounts: dict[str, int]) -> dict[str, float | None]:
    """Проценты через точную дробь; None, если делить не на что."""
    whole = sum(amounts.values())
    return {k: float(Fraction(100 * v, whole)) if whole else None for k, v in amounts.items()}


def slices(data: dict) -> list[str | None]:
    """Весь период, каждый релиз и «без релиза»."""
    return [None, *sorted(r["tag"] for r in data["releases"]), UNRELEASED]
