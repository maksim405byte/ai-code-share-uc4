import json

import pytest

from etl.dq_checks import check_source, main


def check(data: dict) -> dict:
    return check_source(json.dumps(data).encode(), "test.json")[1]


def failed_ids(report: dict) -> set[str]:
    return {c["id"] for c in report["checks"] if c["status"] == "failed"}


def warning_ids(report: dict) -> set[str]:
    return {c["id"] for c in report["checks"] if c["status"] == "warning"}


def mr(data: dict, iid: int) -> dict:
    return next(m for m in data["merge_requests"] if m["iid"] == iid)


BREAKERS = {
    "unique_reference_keys": lambda d: d["users"].append(dict(d["users"][0])),
    "mr_key_unique": lambda d: d["merge_requests"].append({**mr(d, 1), "id": 1}),
    "mr_iid_unique": lambda d: d["merge_requests"].append({**mr(d, 1), "id": 1, "project_id": 11}),
    "diff_mr_exists": lambda d: d["diffs"].append({**d["diffs"][0], "mr_iid": 999}),
    "mr_has_diff": lambda d: d.update(diffs=[x for x in d["diffs"] if x["mr_iid"] != 10]),
    "diff_pair_unique": lambda d: d["diffs"].append(dict(d["diffs"][0])),
    "diff_lines_non_negative": lambda d: d["diffs"][0].update(removed_lines=-5),
    "mr_files_match_diffs": lambda d: mr(d, 1)["files"].append("extra.py"),
    "actor_reserved_values": lambda d: d["users"].append({"id": 0, "username": "someone"}),
    "project_refs_exist": lambda d: mr(d, 1).update(project_id=999),
    "mr_release_exists": lambda d: mr(d, 1).update(release_tag="v9.9.9"),
    "release_tag_not_reserved": lambda d: d["releases"].append(
        {**d["releases"][0], "id": 3, "tag": "unreleased"}
    ),
    "release_tag_only_merged": lambda d: mr(d, 8).update(release_tag="v1.0.0"),
    "merged_at_matches_state": lambda d: mr(d, 1).update(merged_at=None),
    "merged_not_after_release": lambda d: mr(d, 1).update(merged_at="2026-02-01T00:00:00Z"),
}


FR4_CHECKS = {
    "discussion_id_unique",
    "discussion_mr_exists",
    "discussion_has_notes",
    "note_id_unique",
    "note_author_exists",
    "resolved_by_exists",
    "resolved_by_consistency",
    "thread_resolver_ambiguous",
    "pipeline_mr_exists",
    "pipeline_status_valid",
    "check_status_valid",
}


def test_mini_passes(mini):
    report = check(mini)
    assert report["status"] == "passed"
    assert report["error_count"] == 0
    assert report["warning_count"] == 0
    assert set(BREAKERS) | FR4_CHECKS | {"schema_valid", "mr_author_known"} == {
        c["id"] for c in report["checks"]
    }


AUTHOR_BREAKERS = {
    "author is null": lambda m: m.update(author=None),
    "no author key": lambda m: m.pop("author"),
    "empty author": lambda m: m.update(author={}),
    "null author id": lambda m: m.update(author={"id": None}),
    "author not in users": lambda m: m.update(author={"id": 999}),
}


@pytest.mark.parametrize("case", AUTHOR_BREAKERS)
def test_missing_author_is_a_warning_not_an_error(mini, case):
    AUTHOR_BREAKERS[case](mr(mini, 1))
    report = check(mini)
    assert report["status"] == "passed"
    assert report["error_count"] == 0
    assert report["warning_count"] == 1
    assert warning_ids(report) == {"mr_author_known"}
    assert failed_ids(report) == set()


@pytest.mark.parametrize("author", ["7", {"id": "7"}, 7])
def test_malformed_author_is_still_a_schema_error(mini, author):
    mr(mini, 1)["author"] = author
    assert failed_ids(check(mini)) == {"schema_valid"}


@pytest.mark.parametrize("check_id", BREAKERS)
def test_violation_is_detected(mini, check_id):
    BREAKERS[check_id](mini)
    report = check(mini)
    assert report["status"] == "failed"
    assert check_id in failed_ids(report)


@pytest.mark.parametrize(
    "breaker",
    [
        lambda d: d["diffs"][0].update(added_lines="40"),
        lambda d: mr(d, 1).update(created_at="2026-01-02T10:00:00"),  # без часового пояса
        lambda d: mr(d, 1).update(state="draft"),
        lambda d: d.pop("releases"),
    ],
)
def test_schema_violation_is_detected(mini, breaker):
    breaker(mini)
    assert failed_ids(check(mini)) == {"schema_valid"}


@pytest.mark.parametrize("tag", ["unreleased", "all", " Unreleased "])
def test_reserved_release_tag(mini, tag):
    mini["releases"].append({**mini["releases"][0], "id": 3, "tag": tag})
    assert failed_ids(check(mini)) == {"release_tag_not_reserved"}


def test_broken_json_is_reported():
    data, report = check_source(b"{not json", "broken.json")
    assert data is None
    assert failed_ids(report) == {"schema_valid"}


def test_report_is_deterministic(mini):
    assert check(mini) == check(mini)


def test_cli(mini, tmp_path, capsys):
    source, report = tmp_path / "data.json", tmp_path / "report.json"
    args = ["--source", str(source), "--report", str(report)]
    source.write_text(json.dumps(mini), encoding="utf-8")
    assert main(args) == 0
    mr(mini, 1)["author"] = None
    source.write_text(json.dumps(mini), encoding="utf-8")
    assert main(args) == 0  # предупреждение не мешает загрузке
    assert "ВНИМАНИЕ mr_author_known" in capsys.readouterr().err
    mr(mini, 1)["author"] = {"id": 2}
    mini["diffs"][0]["added_lines"] = -1
    source.write_text(json.dumps(mini), encoding="utf-8")
    assert main(args) == 1
    assert json.loads(report.read_text(encoding="utf-8"))["error_count"] == 1
    assert main(["--source", str(tmp_path / "no.json")]) == 2
