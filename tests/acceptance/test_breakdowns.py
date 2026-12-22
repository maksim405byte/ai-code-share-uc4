"""Приёмка UC-4: разбивки по проектам, агентам, расширениям и файлам против эталона по JSON."""

import json
from collections import defaultdict
from pathlib import Path, PurePosixPath

import pytest

from core.metrics import compute_file_share, compute_share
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


def expected_groups(data, group_by, metric, coverage):
    mrs = {m["iid"]: m for m in data["merge_requests"]
           if coverage == "all" or m["state"] == "merged"}
    types = {u["id"]: ref.actor_type(u) for u in data["users"]}
    result = defaultdict(lambda: dict.fromkeys(ref.CATEGORIES, 0))
    for diff in data["diffs"]:
        mr = mrs.get(diff["mr_iid"])
        if mr is None:
            continue
        key = {
            "project": mr["project_id"],
            "author": mr["author"]["id"],
            "extension": PurePosixPath(diff["file_path"]).suffix[1:].lower() or None,
        }[group_by]
        amount = diff["added_lines"] + (diff["removed_lines"] if metric == "M1" else 0)
        result[key][types[mr["author"]["id"]]] += amount
    return dict(result)


@pytest.mark.parametrize("coverage", ["merged", "all"])
@pytest.mark.parametrize("metric", ["M1", "M2"])
@pytest.mark.parametrize("group_by", ["project", "author", "extension"])
def test_groups_match_reference(loaded, group_by, metric, coverage):
    data, (mrs, changes, _) = loaded
    report = compute_share(mrs, metric=metric, group_by=group_by, file_changes=changes,
                           scope=ScopeParams(coverage=coverage))
    actual = {g["key"]: {c: v["measure_value"] for c, v in g["categories"].items()}
              for g in report["groups"]}
    assert actual == expected_groups(data, group_by, metric, coverage)


@pytest.mark.parametrize("coverage", ["merged", "all"])
def test_file_counts_match_reference(loaded, coverage):
    data, (mrs, changes, _) = loaded
    types = {u["id"]: ref.actor_type(u) for u in data["users"]}
    owners = {m["iid"]: (m["project_id"], types[m["author"]["id"]])
              for m in data["merge_requests"] if coverage == "all" or m["state"] == "merged"}
    touched = defaultdict(set)
    for diff in data["diffs"]:
        if diff["mr_iid"] in owners and diff["added_lines"] + diff["removed_lines"] > 0:
            project, actor = owners[diff["mr_iid"]]
            touched[project, diff["file_path"]].add(actor)
    report = compute_file_share(mrs, file_changes=changes, scope=ScopeParams(coverage=coverage))
    assert report["file_count"] == len(touched)
    assert report["mixed_file_count"] == sum(len(a) > 1 for a in touched.values())
    for category in ref.CATEGORIES:
        assert report["categories"][category]["file_count"] == sum(
            category in actors for actors in touched.values())


# Контрольные значения на реальных данных.
def test_control_values(tmp_path):
    data = json.loads(DATASETS["real"].read_text(encoding="utf-8"))
    mrs, changes, _ = run_pipeline(data, tmp_path)

    def measured(metric):
        totals = compute_share(mrs, metric=metric)["totals"]["categories"]
        return {c: v["measure_value"] for c, v in totals.items()}

    assert measured("M2") == {"ai_agent": 32254, "human": 12978, "unknown": 604}
    assert measured("M3") == {"ai_agent": 90, "human": 34, "unknown": 2}
    everything = compute_share(mrs, scope=ScopeParams(coverage="all"))
    assert everything["totals"]["measure_value"] == 143696
    assert sum(c.added_lines + c.removed_lines for c in changes if c.iid == 1) == 307
