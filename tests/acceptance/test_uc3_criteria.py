import hashlib
import json
from pathlib import Path

import pytest

from tests.support.effectiveness_reference import calculate, score

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data/raw/dataset_case_effectiveness_2.json"
GOLDEN = ROOT / "tests/golden/effectiveness_expected_v1.json"


def test_uc3_independent_reference_matches_golden():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = calculate(data)

    source_bytes = SOURCE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(source_bytes).hexdigest() == expected["source_sha256"]
    assert actual["totals"] == expected["totals"]
    assert actual["groups"] == {
        key: {k: v for k, v in expected["groups"][key].items() if k != "score"}
        for key in actual["groups"]
    }
    assert actual["actors"] == expected["actors"]
    assert actual["roles"] == expected["roles"]
    assert actual["projects"] == expected["projects"]


def test_uc3_reference_matches_plan_control_totals():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    report = calculate(data)
    assert report["totals"] == {
        "merge_requests": 260,
        "eligible_threads": 962,
        "excluded_discussions": 26,
        "pipelines": 241,
    }
    assert {
        actor: (group["mr_total"], group["merged"], group["closed"], group["opened"],
                group["release"], group["threads"], group["resolved_threads"],
                group["unresolved_threads"], group["self_resolved_threads"])
        for actor, group in report["groups"].items()
    } == {
        "ai_agent": (177, 90, 43, 44, 80, 629, 328, 301, 64),
        "human": (74, 34, 20, 20, 31, 296, 180, 116, 68),
        "unknown": (9, 2, 2, 5, 2, 37, 21, 16, 3),
    }


def test_uc3_pipeline_missing_and_not_configured_are_not_failures():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    report = calculate(data)
    ai = report["groups"]["ai_agent"]
    assert (ai["lint_success"], ai["lint_failed"], ai["lint_not_configured"], ai["lint_missing"]) == (80, 22, 63, 12)
    assert (ai["tests_success"], ai["tests_failed"], ai["tests_not_configured"], ai["tests_missing"]) == (78, 35, 52, 12)
    assert (ai["sast_success"], ai["sast_failed"], ai["sast_not_configured"], ai["sast_missing"]) == (62, 0, 103, 12)


def test_uc3_score_is_auditable_and_uses_one_weight_profile():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    report = calculate(data)
    ai = score(report["groups"]["ai_agent"])
    assert ai["value"] == 53.46101475
    assert sum(ai["contributions"].values()) == pytest.approx(ai["value"], abs=1e-8)
    assert ai["weights"] == {
        "E1": 15, "E2": 10, "E3": 5, "E4": 20,
        "E5": 20, "E6": 10, "E7": 15, "E8": 5,
    }


def test_uc3_score_refuses_to_score_when_positive_weight_metric_is_unavailable():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    report = calculate(data)
    group = dict(report["groups"]["ai_agent"])
    group["metrics"] = dict(group["metrics"])
    group["metrics"]["E8"] = dict(group["metrics"]["E8"], value=None)
    assert score(group)["value"] is None
