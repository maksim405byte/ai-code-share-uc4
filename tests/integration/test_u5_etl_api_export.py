"""ETL -> SQLite repositories -> FastAPI -> JSON/CSV/XLSX export smoke test."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api.dependencies import get_effectiveness_snapshot, get_snapshot
from api.main import app
from core.effectiveness_repository import SQLiteEffectivenessRepository
from core.repository import SQLiteRepository
from etl.load import load as load_dataset


def test_u5_etl_core_api_and_all_export_formats(tmp_path):
    root = Path(__file__).resolve().parents[2]
    db_path = tmp_path / "uc3-e2e.sqlite"
    loaded = load_dataset(root / "data/raw/dataset_case_effectiveness_2.json", db_path, None)
    assert loaded["fr4_rows"] == {
        "discussions": 988,
        "discussion_notes": 2510,
        "pipeline_results": 241,
    }

    app.dependency_overrides[get_effectiveness_snapshot] = lambda: (
        SQLiteEffectivenessRepository(db_path).read_snapshot()
    )
    app.dependency_overrides[get_snapshot] = lambda: SQLiteRepository(db_path).read_snapshot()
    try:
        with TestClient(app) as client:
            score_body = {
                "weights": {
                    "E1": 15, "E2": 10, "E3": 5, "E4": 20,
                    "E5": 20, "E6": 10, "E7": 15, "E8": 5,
                },
                "thresholds": {
                    f"E{i}": {"min_denominator": 1 if i == 5 else 5}
                    for i in range(1, 9)
                },
                "group_by": "actor_type",
            }
            score = client.post("/api/v1/effectiveness/score", json=score_body)
            assert score.status_code == 200
            score_data = score.json()
            assert score_data["totals"]["mr_count"] == 260
            assert {row["key"] for row in score_data["groups"]} == {
                "ai_agent", "human", "unknown",
            }

            explain = client.get(
                "/api/v1/effectiveness/explain?actor_type=ai_agent",
            )
            assert explain.status_code == 200
            assert len(explain.json()["rows"]) == 177

            # Фильтры периода, проекта и типа актора реально сужают выборку.
            filtered = client.post("/api/v1/effectiveness/score", json={
                **score_body,
                "project_ids": [101],
                "actor_types": ["ai_agent"],
                "created_from": "2026-02-01T00:00:00Z",
                "created_to": "2026-03-01T00:00:00Z",
            })
            assert filtered.status_code == 200
            assert 0 < filtered.json()["totals"]["mr_count"] < 177

            # Настраиваемые веса влияют на score; малый срез объясняет null.
            weighted = client.post("/api/v1/effectiveness/score", json={
                **score_body,
                "weights": {"E1": 100, **{f"E{i}": 0 for i in range(2, 9)}},
            })
            assert weighted.status_code == 200
            assert weighted.json()["totals"]["metrics"]["E1"]["weight"] == 100

            insufficient = client.post("/api/v1/effectiveness/score", json={
                **score_body,
                "created_from": "2026-02-01T00:00:00Z",
                "created_to": "2026-02-02T00:00:00Z",
            })
            assert insufficient.status_code == 200
            assert insufficient.json()["totals"]["score"] is None
            assert insufficient.json()["totals"]["metrics"]["E1"]["reasons"]

            comparison = client.get("/api/v1/effectiveness/actors/7")
            assert comparison.status_code == 200
            comparison_data = comparison.json()["comparison"]
            assert "humans" in comparison_data
            assert "other_agents" in comparison_data

            # /ai-share project labels contain the actual group path used by UI.
            project_catalog = client.get(
                "/api/v1/ai-share?coverage=all&group_by=project",
            )
            assert project_catalog.status_code == 200
            assert {row["label"] for row in project_catalog.json()["groups"]} == {"shop"}

            exported_json = client.post(
                "/api/v1/effectiveness/export?format=json", json=score_body,
            )
            assert exported_json.status_code == 200
            json_data = json.loads(exported_json.content)
            assert json_data["totals"]["mr_count"] == 260

            exported_csv = client.post(
                "/api/v1/effectiveness/export?format=csv", json=score_body,
            )
            assert exported_csv.status_code == 200
            csv_rows = list(csv.reader(io.StringIO(exported_csv.text)))
            assert len(csv_rows) >= 4
            assert any("ai_agent" in cell for row in csv_rows for cell in row)

            exported_xlsx = client.post(
                "/api/v1/effectiveness/export?format=xlsx", json=score_body,
            )
            assert exported_xlsx.status_code == 200
            workbook = load_workbook(io.BytesIO(exported_xlsx.content), read_only=True)
            try:
                sheet = workbook.active
                values = list(sheet.iter_rows(values_only=True))
                assert len(values) >= 4
                assert any(
                    "ai_agent" in str(cell)
                    for row in values for cell in row if cell is not None
                )
            finally:
                workbook.close()
    finally:
        app.dependency_overrides.clear()
