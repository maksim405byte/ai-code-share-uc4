from fastapi import APIRouter, Depends

from api.dependencies import get_effectiveness_snapshot
from core.effectiveness_repository import EffectivenessSnapshot

router = APIRouter(tags=["actors"])


@router.get("/actors")
def actors(snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot)):
    seen: dict[int, dict] = {}
    for mr in snapshot.mrs:
        if mr.author_id is None:
            continue
        entry = seen.setdefault(mr.author_id, {
            "author_id": mr.author_id,
            "actor_type": mr.actor_type or "unknown",
            "roles": set(),
        })
        if mr.role:
            entry["roles"].add(mr.role)
    return {
        "actors": [
            {
                "author_id": a["author_id"],
                "actor_type": a["actor_type"],
                "roles": sorted(a["roles"]),
            }
            for a in sorted(seen.values(), key=lambda x: x["author_id"])
        ]
    }