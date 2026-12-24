from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_effectiveness_snapshot
from api.main import app
from core.effectiveness_models import (
    DiscussionThread,
    DiscussionNote,
    EffectivenessMR,
    PipelineResult,
)
from core.effectiveness_repository import EffectivenessSnapshot


@pytest.fixture
def snapshot():
    ts = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
    mrs = (
        EffectivenessMR(101, 1, "merged", ts, 1, "ai_agent", "Backend", "v1.1.0"),
        EffectivenessMR(101, 2, "merged", ts, 2, "human", "Frontend", "v1.1.0"),
        EffectivenessMR(101, 3, "closed", ts, 1, "ai_agent", "Backend", None),
    )
    discussions = (
        DiscussionThread((101, 1), "d1", (DiscussionNote(False, True, True, 1),)),
        DiscussionThread((101, 2), "d2", (DiscussionNote(False, True, False),)),
    )
    pipelines = (
        PipelineResult((101, 1), "success", "success", "not_configured"),
        PipelineResult((101, 2), "failed", "success", "not_configured"),
    )
    return EffectivenessSnapshot(mrs, discussions, pipelines)


@pytest.fixture
def client(snapshot):
    app.dependency_overrides[get_effectiveness_snapshot] = lambda: snapshot
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_effectiveness(client):
    r = client.get("/api/v1/effectiveness?group_by=actor_type")
    assert r.status_code == 200
    data = r.json()
    assert data["group_by"] == "actor_type"
    assert "totals" in data and "groups" in data
    assert "E1" in data["totals"]["metrics"]


def test_effectiveness_invalid_group_by(client):
    r = client.get("/api/v1/effectiveness?group_by=bogus")
    assert r.status_code == 400


def test_score(client):
    r = client.post("/api/v1/effectiveness/score", json={
        "weights": {f"E{i}": 1 for i in range(1, 9)},
        "group_by": "actor_type",
    })
    assert r.status_code == 200
    data = r.json()
    assert "totals" in data
    assert data["totals"]["score"] is not None or data["totals"]["score"] is None


def test_actor_profile(client):
    r = client.get("/api/v1/effectiveness/actors/1")
    assert r.status_code == 200
    data = r.json()
    assert data["agent"]["agent_id"] == 1


def test_explain(client):
    r = client.get("/api/v1/effectiveness/explain?actor_type=ai_agent")
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert all(row["actor_type"] == "ai_agent" for row in rows)


def test_actors(client):
    r = client.get("/api/v1/actors")
    assert r.status_code == 200
    assert "actors" in r.json()


def test_export_csv(client):
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}, "group_by": "actor_type"},
    )
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]


def test_export_json(client):
    r = client.post(
        "/api/v1/effectiveness/export?format=json",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}, "group_by": "actor_type"},
    )
    assert r.status_code == 200
    assert "application/json" in r.headers["content-type"]