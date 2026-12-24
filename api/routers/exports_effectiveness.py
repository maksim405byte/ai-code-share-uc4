import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from api.dependencies import get_effectiveness_snapshot
from api.services import effectiveness_service as svc
from core.effectiveness_repository import EffectivenessSnapshot

router = APIRouter(tags=["export"])


@router.post("/effectiveness/export")
def export_effectiveness(
    body: dict,
    format: str = Query("csv"),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    if format not in ("csv", "xlsx", "json"):
        raise HTTPException(400, "format must be csv, xlsx or json")

    weights = body.get("weights") or None
    group_by = body.get("group_by", "actor_type")
    try:
        data = svc.post_score(
            snapshot,
            weights=weights,
            thresholds=body.get("thresholds"),
            name=body.get("name"),
            group_by=group_by,
            created_from=body.get("created_from"),
            created_to=body.get("created_to"),
            project_ids=body.get("project_ids"),
            author_ids=body.get("author_ids"),
            actor_types=body.get("actor_types"),
            roles=body.get("roles"),
        )
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e))

    fname = f"effectiveness_{group_by}"

    if format == "json":
        return Response(
            content=json.dumps(data, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{fname}.json"'},
        )

    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["group", "score", "mr_count"] + [f"E{i}" for i in range(1, 9)])
        totals = data["totals"]
        w.writerow(["total", totals["score"], totals["mr_count"]] + [
            totals["metrics"][f"E{i}"]["value"] for i in range(1, 9)
        ])
        for g in data["groups"]:
            w.writerow([g["key"], g["score"]["score"], g["score"]["mr_count"]] + [
                g["score"]["metrics"][f"E{i}"]["value"] for i in range(1, 9)
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'},
        )

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "effectiveness"
    ws.append(["group", "score", "mr_count"] + [f"E{i}" for i in range(1, 9)])
    totals = data["totals"]
    ws.append(["total", totals["score"], totals["mr_count"]] + [
        totals["metrics"][f"E{i}"]["value"] for i in range(1, 9)
    ])
    for g in data["groups"]:
        ws.append([str(g["key"]), g["score"]["score"], g["score"]["mr_count"]] + [
            g["score"]["metrics"][f"E{i}"]["value"] for i in range(1, 9)
        ])
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'},
    )