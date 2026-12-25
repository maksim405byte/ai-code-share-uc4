import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from api.dependencies import get_effectiveness_snapshot
from api.schemas.effectiveness import ScoreRequest
from api.services import effectiveness_service as svc
from core.effectiveness_repository import EffectivenessSnapshot

router = APIRouter(tags=["export"])


def _reasons(cell: dict) -> str:
    """Собрать коды причин из metrics[*].reasons в строку через запятую."""
    codes: list[str] = []
    for metric, m in (cell.get("metrics") or {}).items():
        for r in m.get("reasons") or []:
            codes.append(f"{metric}:{r.get('code')}")
    return ",".join(codes)


@router.post("/effectiveness/export")
def export_effectiveness(
    body: ScoreRequest,
    format: str = Query("csv"),
    snapshot: EffectivenessSnapshot = Depends(get_effectiveness_snapshot),
):
    if format not in ("csv", "xlsx", "json"):
        raise HTTPException(400, "format must be csv, xlsx or json")

    try:
        data = svc.post_score(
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
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e))

    fname = f"effectiveness_{body.group_by}"

    if format == "json":
        payload = {
            "weights": body.weights,
            "thresholds": body.thresholds,
            "profile": body.name,
            "group_by": body.group_by,
            **data,
        }
        return Response(
            content=json.dumps(payload, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{fname}.json"'},
        )

    header = ["group", "score", "mr_count"] + [f"E{i}" for i in range(1, 9)] + ["reasons"]

    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        totals = data["totals"]
        w.writerow(
            ["total", totals["score"], totals["mr_count"]]
            + [totals["metrics"][f"E{i}"]["value"] for i in range(1, 9)]
            + [_reasons(totals)]
        )
        for g in data["groups"]:
            w.writerow(
                [g["key"], g["score"]["score"], g["score"]["mr_count"]]
                + [g["score"]["metrics"][f"E{i}"]["value"] for i in range(1, 9)]
                + [_reasons(g["score"])]
            )
        w.writerow([])
        w.writerow([
            "meta",
            json.dumps(body.weights, ensure_ascii=False),
            json.dumps(body.thresholds, ensure_ascii=False),
            body.name or "",
            body.group_by,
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
    ws.append(header)
    totals = data["totals"]
    ws.append(
        ["total", totals["score"], totals["mr_count"]]
        + [totals["metrics"][f"E{i}"]["value"] for i in range(1, 9)]
        + [_reasons(totals)]
    )
    for g in data["groups"]:
        ws.append(
            [str(g["key"]), g["score"]["score"], g["score"]["mr_count"]]
            + [g["score"]["metrics"][f"E{i}"]["value"] for i in range(1, 9)]
            + [_reasons(g["score"])]
        )
    ws.append([])
    ws.append([
        "meta",
        json.dumps(body.weights, ensure_ascii=False),
        json.dumps(body.thresholds, ensure_ascii=False),
        body.name or "",
        body.group_by,
    ])
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'},
    )