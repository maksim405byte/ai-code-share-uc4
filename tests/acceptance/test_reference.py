"""ТЗ 11 «Корректность»: значения системы совпадают с независимым эталоном."""

import json
from pathlib import Path

import pytest

from core.metrics import compute_share
from core.scopes import ScopeParams
from tests.support import reference as ref
from tests.support.pipeline import run_pipeline

ROOT = Path(__file__).resolve().parents[2]
DATASETS = {
    "mini": ROOT / "tests" / "fixtures" / "mini.json",
    "real": ROOT / "data" / "raw" / "dataset_case_effectiveness_2.json",
}


@pytest.fixture(scope="module", params=DATASETS)
def loaded(request, tmp_path_factory):
    data = json.loads(DATASETS[request.param].read_text(encoding="utf-8"))
    return data, run_pipeline(data, tmp_path_factory.mktemp(request.param))


@pytest.mark.parametrize("coverage", ["merged", "all"])
@pytest.mark.parametrize("metric", ["M1", "M2", "M3"])
def test_every_slice_matches_reference(loaded, metric, coverage):
    data, (mrs, _, _) = loaded
    rows = ref.mr_rows(data)
    for release in ref.slices(data):
        scope = ScopeParams(coverage=coverage, release_tags=None if release is None else (release,))
        actual = compute_share(mrs, metric=metric, scope=scope)["totals"]["categories"]
        expected = ref.totals(rows, metric, release, coverage)
        assert {k: v["measure_value"] for k, v in actual.items()} == expected, release
        for category, share in ref.shares(expected).items():
            got = actual[category]["share"]
            assert got == (None if share is None else pytest.approx(share)), (release, category)


# Числа посчитаны вручную (tests/fixtures/README.md) и проверяют сам эталон.
@pytest.mark.parametrize("metric, release, coverage, expected", [
    ("M1", "v1.0.0", "merged", (150, 50, 50)),
    ("M1", "v1.1.0", "merged", (300, 200, 0)),
    ("M1", "unreleased", "merged", (100, 0, 150)),
    ("M1", None, "merged", (550, 250, 200)),
    ("M1", None, "all", (1050, 450, 200)),
    ("M2", None, "merged", (460, 160, 190)),
    ("M3", None, "merged", (3, 2, 2)),
])
def test_reference_matches_hand_calculation(metric, release, coverage, expected):
    data = json.loads(DATASETS["mini"].read_text(encoding="utf-8"))
    actual = ref.totals(ref.mr_rows(data), metric, release, coverage)
    assert tuple(actual[c] for c in ref.CATEGORIES) == expected


def test_reference_on_real_data_matches_team_control_values():
    data = json.loads(DATASETS["real"].read_text(encoding="utf-8"))
    assert ref.totals(ref.mr_rows(data)) == {"ai_agent": 49245, "human": 20452, "unknown": 1045}
