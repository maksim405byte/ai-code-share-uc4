"""Эталонный файл актуален, и система выдаёт те же числа."""

import json

import pytest

from core.metrics import compute_file_share, compute_share
from core.scopes import ScopeParams
from tests.golden.build_expected import SOURCE, TARGET, build
from tests.support.pipeline import run_pipeline


@pytest.fixture(scope="module")
def expected():
    return json.loads(TARGET.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    data = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    return run_pipeline(data, tmp_path_factory.mktemp("golden"))


def test_golden_file_is_up_to_date(expected):
    assert expected == build(), "пересоберите: py -m tests.golden.build_expected"


def values(block):
    return {c: v["measure_value"] for c, v in block["categories"].items()}


@pytest.mark.parametrize("coverage", ["merged", "all"])
def test_system_matches_golden(expected, models, coverage):
    mrs, changes, _ = models
    golden = expected["coverage"][coverage]
    for metric, sections in golden["metrics"].items():
        for release, want in sections["releases"].items():
            tags = None if release == "total" else (release,)
            scope = ScopeParams(coverage=coverage, release_tags=tags)
            got = compute_share(mrs, metric=metric, scope=scope)["totals"]
            assert values(got) == want["lines_or_mr"], (metric, release)
        for group_by in ("project", "author", "extension"):
            if group_by not in sections:
                continue
            report = compute_share(mrs, metric=metric, group_by=group_by, file_changes=changes,
                                   scope=ScopeParams(coverage=coverage))
            got = {"" if g["key"] is None else str(g["key"]): values(g) for g in report["groups"]}
            want = {k: v["lines_or_mr"] for k, v in sections[group_by].items()}
            assert got == want, (metric, group_by)
    report = compute_file_share(mrs, file_changes=changes, scope=ScopeParams(coverage=coverage))
    assert report["file_count"] == golden["files"]["total"]
    assert report["mixed_file_count"] == golden["files"]["mixed"]
    for category, block in report["categories"].items():
        assert block["file_count"] == golden["files"][category]
