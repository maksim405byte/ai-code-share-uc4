import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from api.dependencies import get_snapshot
from api.services import report_service as svc
from core.repository import RepositorySnapshot

router = APIRouter(tags=["export"])


@router.get("/export/ai-share")
def export_ai_share(
    release: str = Query("all"),
    coverage: str = Query("merged"),
    measure: str = Query("churn"),
    format: str = Query("csv"),
    snapshot: RepositorySnapshot = Depends(get_snapshot),
):
    if format not in ("csv", "xlsx", "json"):
        raise HTTPException(400, "format must be csv, xlsx or json")
    data = svc.get_ai_share(
        snapshot, release=release, coverage=coverage,
        measure=measure, group_by="project",
    )
    fname = f"ai_share_{release}_{coverage}_{measure}"

    if format == "json":
        return Response(
            content=json.dumps(data, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{fname}.json"'},
        )

    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["key", "label", "mr_count", "churn_lines", "added_lines", "ai_share"])
        for g in data["groups"]:
            w.writerow([
                g.get("key"), g.get("label", ""),
                g["mr_count"], g["churn_lines"], g["added_lines"],
                g.get("ai"),
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'},
        )

    # xlsx
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "ai_share"
    ws.append(["key", "label", "mr_count", "churn_lines", "added_lines", "ai_share"])
    for g in data["groups"]:
        ws.append([
            str(g.get("key")), g.get("label", ""),
            g["mr_count"], g["churn_lines"], g["added_lines"],
            g.get("ai"),
        ])
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'},
    )