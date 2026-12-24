from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_snapshot
from api.main import app
from core.models import (
    NormalizedFileChange,
    NormalizedMR,
    NormalizedRelease,
    ReportContext,
)
from core.repository import RepositorySnapshot


@pytest.fixture
def snapshot():
    ts = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
    ctx = ReportContext("1.0.0", "ab" * 32, ts)
    mrs = (
        NormalizedMR(
            101, 1, "merged", 10, 5, "ai_agent", "v1.1.0", "shop", 1,
            "Backend", ts, "MR 1", "AI Backend",
        ),
        NormalizedMR(
            101, 2, "merged", 8, 2, "human", "v1.1.0", "shop", 2,
            "Frontend", ts, "MR 2", "Иван",
        ),
    )
    changes = (
        NormalizedFileChange(101, 1, "src/a.py", 10, 5),
        NormalizedFileChange(101, 2, "src/b.ts", 8, 2),
    )
    releases = (NormalizedRelease("v1.1.0", ts),)
    return RepositorySnapshot(mrs, changes, releases, ctx)


@pytest.fixture
def client(snapshot):
    app.dependency_overrides[get_snapshot] = lambda: snapshot
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_meta(client):
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    body = r.json()
    assert body["metric_version"] == "1.0.0"
    assert body["contract_version"] == "1.0.0"
    assert body["dataset_sha256"] == "ab" * 32


def test_ai_share_project(client):
    r = client.get(
        "/api/v1/ai-share?release=all&coverage=merged&measure=churn&group_by=project"
    )
    assert r.status_code == 200
    data = r.json()
    assert "totals" in data and "groups" in data
    assert data["totals"]["categories"]["ai_agent"]["share"] == pytest.approx(15 / 25 * 100)


def test_ai_share_author_enriched(client):
    r = client.get(
        "/api/v1/ai-share?release=all&coverage=merged&measure=churn&group_by=author"
    )
    assert r.status_code == 200
    groups = r.json()["groups"]
    assert any(g.get("label") == "AI Backend" for g in groups)
    assert any(g.get("actor_type") == "human" for g in groups)


def test_ai_share_invalid_coverage(client):
    r = client.get(
        "/api/v1/ai-share?release=all&coverage=bogus&measure=churn&group_by=project"
    )
    assert r.status_code == 400


def test_ai_share_file_mr_count_400(client):
    r = client.get(
        "/api/v1/ai-share?release=all&coverage=merged&measure=mr_count&group_by=file"
    )
    assert r.status_code == 400


def test_trend(client):
    r = client.get("/api/v1/ai-share/trend")
    assert r.status_code == 200
    assert "points" in r.json()


def test_explain_actor(client):
    r = client.get(
        "/api/v1/ai-share/explain?release=all&coverage=merged&measure=churn&actor_type=ai_agent"
    )
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert rows
    assert all(row["actor_type"] == "ai_agent" for row in rows)


def test_explain_group_key(client):
    r = client.get(
        "/api/v1/ai-share/explain?release=all&coverage=merged&measure=churn"
        "&group_by=project&group_key=101"
    )
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert all(row["project_id"] == 101 for row in rows)


def test_export_csv(client):
    r = client.get(
        "/api/v1/export/ai-share?release=v1.1.0&coverage=merged&measure=churn&format=csv"
    )
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "key,label" in r.text


def test_export_json(client):
    r = client.get(
        "/api/v1/export/ai-share?release=v1.1.0&coverage=merged&measure=churn&format=json"
    )
    assert r.status_code == 200
    assert "application/json" in r.headers["content-type"]


def test_export_xlsx(client):
    r = client.get(
        "/api/v1/export/ai-share?release=v1.1.0&coverage=merged&measure=churn&format=xlsx"
    )
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
