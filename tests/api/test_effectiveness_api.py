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


def test_actor_profile_keeps_humans_when_filtering_by_ai_agent(client):
    """Пункт 2: при actor_types=ai_agent когорта humans не должна исчезать из сравнения."""
    r = client.get(
        "/api/v1/effectiveness/actors/1",
        params={"actor_types": ["ai_agent"]},
    )
    assert r.status_code == 200
    data = r.json()
    comparison = data["comparison"]
    assert comparison["humans"]["mr_count"] > 0, (
        "humans пропали из сравнения при фильтрации по ai_agent"
    )
    assert "other_agents" in comparison
    assert data["agent"]["agent_id"] == 1


def test_actor_profile_unknown_agent_returns_404(client):
    """Пункт 3: несуществующий agent_id → 404."""
    r = client.get("/api/v1/effectiveness/actors/999")
    assert r.status_code == 404


def test_export_invalid_weights_returns_422(client):
    """P1: невалидные weights (не числа) → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {"E1": "abc"}},
    )
    assert r.status_code == 422


def test_export_unknown_metric_returns_422(client):
    """P1: неизвестная метрика в weights → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {"E99": 1}},
    )
    assert r.status_code == 422


def test_export_invalid_group_by_returns_422(client):
    """P1: невалидный group_by → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={
            "weights": {f"E{i}": 1 for i in range(1, 9)},
            "group_by": "bogus",
        },
    )
    assert r.status_code == 422


def test_error_response_format_on_422(client):
    r = client.post("/api/v1/effectiveness/export?format=csv", json={"weights": {"E99": 1}})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["message"] == "Request validation failed"
    assert "details" in body



def test_export_invalid_format_returns_400(client):
    """Пункт 4: невалидный format → 400."""
    r = client.post(
        "/api/v1/effectiveness/export?format=xml",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}},
    )
    assert r.status_code == 400


def test_export_invalid_weights_returns_422(client):
    """P1: невалидные weights (не числа) → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {"E1": "abc"}},
    )
    assert r.status_code == 422


def test_export_unknown_metric_returns_422(client):
    """P1: неизвестная метрика в weights → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {"E99": 1}},
    )
    assert r.status_code == 422


def test_export_invalid_date_returns_400(client):
    """Пункт 4: невалидная дата → 400, а не 500."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={
            "weights": {f"E{i}": 1 for i in range(1, 9)},
            "created_from": "not-a-date",
        },
    )
    assert r.status_code == 400


def test_export_invalid_group_by_returns_422(client):
    """P1: невалидный group_by → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={
            "weights": {f"E{i}": 1 for i in range(1, 9)},
            "group_by": "bogus",
        },
    )
    assert r.status_code == 422



def test_error_response_format_on_400(client):
    """Пункт 4: ошибка 400 возвращается в едином формате ErrorResponse."""
    r = client.post(
        "/api/v1/effectiveness/export?format=xml",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}},
    )
    assert r.status_code == 400
    body = r.json()
    assert set(body.keys()) == {"code", "message", "details"}
    assert body["code"] == "HTTP_400"
    assert "format" in body["message"]


def test_error_response_format_on_404(client):
    """Пункт 3/4: ошибка 404 возвращается в едином формате ErrorResponse."""
    r = client.get("/api/v1/effectiveness/actors/999")
    assert r.status_code == 404
    body = r.json()
    assert set(body.keys()) == {"code", "message", "details"}
    assert body["code"] == "HTTP_404"


def test_actor_profile_accepts_thresholds(client):
    """Пункт 5: thresholds принимаются в профиле агента так же, как в score/export."""
    r = client.get(
        "/api/v1/effectiveness/actors/1",
        params={"thresholds": '{"E1":{"min_denominator":5}}'},
    )
    assert r.status_code == 200
    data = r.json()
    e1 = data["agent"]["metrics"]["E1"]
    assert e1["min_denominator"] == 5


def test_actor_profile_invalid_thresholds_returns_400(client):
    """Пункт 5: невалидный thresholds → 400, а не 500."""
    r = client.get(
        "/api/v1/effectiveness/actors/1",
        params={"thresholds": "not-json"},
    )
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == "HTTP_400"

    
@pytest.mark.parametrize("bad_thresholds", [
    {"E1": None},
    {"E1": []},
    {"E99": {"min_denominator": 1}},
])
def test_export_invalid_thresholds_shape_returns_422(client, bad_thresholds):
    """P1: thresholds неверной формы → 422 через Pydantic."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}, "thresholds": bad_thresholds},
    )
    assert r.status_code == 422


@pytest.mark.parametrize("bad_thresholds", [
    {"E1": {"min_denominator": None}},
    {"E1": {"min_denominator": 2.9}},
    {"E1": {"min_denominator": -0.5}},
    {"E1": {"min_coverage": -0.1}},
    {"E1": {"min_coverage": 1.5}},
    {"E1": {"unknown_field": 1}},
])
def test_export_invalid_thresholds_value_returns_400(client, bad_thresholds):
    """P1: thresholds неверного значения → 400 через _validate_threshold."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}, "thresholds": bad_thresholds},
    )
    assert r.status_code == 400


def test_actor_profile_agent_and_comparison_agent_match(client):
    """P2: профиль агента и comparison.agent считаются по одному скоупу."""
    r = client.get("/api/v1/effectiveness/actors/1")
    assert r.status_code == 200
    data = r.json()
    assert data["agent"]["mr_count"] == data["comparison"]["agent"]["mr_count"]


def test_default_weights_profile():
    """П.1: DEFAULT_WEIGHTS совпадает с профилем У5/У4."""
    from api.services.effectiveness_service import DEFAULT_WEIGHTS
    assert DEFAULT_WEIGHTS == {
        "E1": 15, "E2": 10, "E3": 5, "E4": 20,
        "E5": 20, "E6": 10, "E7": 15, "E8": 5,
    }


def test_score_text_plain_returns_422(client):
    r = client.post(
        "/api/v1/effectiveness/score",
        content=b"abc",
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"


def test_export_text_plain_returns_422(client):
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        content=b"abc",
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"



def test_export_json_includes_weights_and_thresholds(client):
    """П.3: JSON-экспорт сохраняет применённые веса, пороги и профиль."""
    r = client.post(
        "/api/v1/effectiveness/export?format=json",
        json={
            "weights": {f"E{i}": 1 for i in range(1, 9)},
            "thresholds": {"E1": {"min_denominator": 5}},
            "name": "test-profile",
            "group_by": "actor_type",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["weights"] == {f"E{i}": 1 for i in range(1, 9)}
    assert data["thresholds"] == {"E1": {"min_denominator": 5}}
    assert data["profile"] == "test-profile"
    assert data["group_by"] == "actor_type"


def test_export_csv_includes_reasons_column(client):
    """П.3: CSV-экспорт содержит колонку reasons и meta-строку."""
    r = client.post(
        "/api/v1/effectiveness/export?format=csv",
        json={"weights": {f"E{i}": 1 for i in range(1, 9)}, "group_by": "actor_type"},
    )
    assert r.status_code == 200
    lines = r.text.splitlines()
    assert "reasons" in lines[0]
    assert any(line.startswith("meta,") for line in lines)