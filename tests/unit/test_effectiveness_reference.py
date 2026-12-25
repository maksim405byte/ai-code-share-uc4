import copy
import json
from pathlib import Path

import pytest

from tests.support.effectiveness_reference import calculate, score

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data/raw/dataset_case_effectiveness_2.json"


@pytest.fixture
def raw():
    return json.loads(SOURCE.read_text(encoding="utf-8"))


def test_period_uses_created_at_and_half_open_interval(raw):
    all_report = calculate(raw)
    first_day = raw["merge_requests"][0]["created_at"][:10]
    start = first_day + "T00:00:00Z"
    end = first_day + "T23:59:59Z"
    report = calculate(raw, start=start, end=end)
    assert report["totals"]["merge_requests"] <= all_report["totals"]["merge_requests"]
    assert report["cohort"]["basis"] == "created_at"
    assert report["cohort"]["interval"] == "[from,to)"


def test_unknown_actor_is_not_merged_into_human_or_ai(raw):
    report = calculate(raw)
    assert report["groups"]["unknown"]["mr_total"] == 9
    assert report["groups"]["ai_agent"]["mr_total"] + report["groups"]["human"]["mr_total"] + report["groups"]["unknown"]["mr_total"] == 260


def test_multiple_pipeline_records_for_one_mr_are_rejected(raw):
    duplicate = copy.deepcopy(raw)
    duplicate["pipelines"].append(copy.deepcopy(duplicate["pipelines"][0]))
    with pytest.raises(ValueError, match="более одного pipeline"):
        calculate(duplicate)


def test_duplicate_mr_iid_is_rejected(raw):
    duplicate = copy.deepcopy(raw)
    duplicate["merge_requests"].append(copy.deepcopy(duplicate["merge_requests"][0]))
    with pytest.raises(ValueError, match="однозначно связать"):
        calculate(duplicate)


@pytest.mark.parametrize("weights", [
    {"E1": -1}, {"E1": float("nan")}, {"E1": float("inf")}, {"E1": 0},
    {}, {"E1": True}, {"E1": 10**400}, {"E9": 1},
])
def test_score_rejects_invalid_weights(raw, weights):
    group = calculate(raw)["groups"]["ai_agent"]
    with pytest.raises(ValueError):
        score(group, weights)


def test_score_returns_null_for_small_sample(raw):
    group = calculate(raw)["groups"]["unknown"]
    assert score(group, min_mrs=10)["reason"] == "insufficient_sample"


def test_score_ignores_sample_thresholds_of_zero_weight_metrics(raw):
    group = calculate(raw)["groups"]["unknown"]
    # При нулевом весе E1–E3 нехватка MR не блокирует расчёт по E4.
    result = score(group, {"E4": 1}, min_mrs=10)
    assert result["value"] is not None
    # При нулевом весе E4–E5 нехватка тредов не блокирует расчёт по E1.
    assert score(group, {"E1": 1}, min_threads=100)["value"] is not None
    # При нулевом весе E6–E8 отсутствие запусков проверок не блокирует расчёт.
    assert score(group, {"E1": 1}, min_check_runs=100)["value"] is not None
    assert result["contributions"]["E1"] == 0.0


def test_score_does_not_require_data_for_zero_weight_metric(raw):
    group = copy.deepcopy(calculate(raw)["groups"]["ai_agent"])
    group["metrics"]["E8"] = dict(group["metrics"]["E8"], value=None)
    result = score(group, {"E1": 1})
    assert result["value"] == group["metrics"]["E1"]["value"]
    assert result["contributions"]["E8"] == 0.0
    assert score(group)["reason"] == "positive_weight_metric_without_data"


def test_score_uses_inverse_direction_for_lower_is_better_metrics(raw):
    group = calculate(raw)["groups"]["ai_agent"]
    original = score(group, {"E3": 100})
    changed = copy.deepcopy(group)
    changed["metrics"]["E3"]["value"] = 0
    better = score(changed, {"E3": 100})
    assert better["value"] > original["value"]
