import hashlib
import json

import pytest

from etl.load import DataQualityError, main

DATA_TABLES = ("actors", "projects", "releases", "merge_requests", "mr_changes")
BY_TYPE = "SELECT actor_type, SUM(changed_lines) FROM {} WHERE state = 'merged' GROUP BY 1"


def remove_mr(data: dict, iid: int) -> None:
    data["merge_requests"] = [m for m in data["merge_requests"] if m["iid"] != iid]
    data["diffs"] = [d for d in data["diffs"] if d["mr_iid"] != iid]


def test_all_records_are_loaded(mini, run_load):
    summary = run_load(mini)
    assert summary["rows"] == {
        "actors": 5,
        "projects": 2,
        "releases": 2,
        "merge_requests": 10,
        "mr_changes": 12,
    }
    assert summary["warnings"] == []


def test_second_load_changes_nothing(mini, run_load, dump):
    assert run_load(mini)["changed_rows"] > 0
    before = dump()
    assert run_load(mini)["changed_rows"] == 0
    assert dump() == before  # включая meta.loaded_at


def test_reload_gives_same_data(mini, run_load, dump):
    run_load(mini)
    before = dump(*DATA_TABLES)
    run_load(mini, reload=True)
    assert dump(*DATA_TABLES) == before


def test_meta_describes_source(mini, run_load, query, tmp_path):
    run_load(mini)
    meta = dict(query("SELECT key, value FROM meta"))
    expected_sha = hashlib.sha256((tmp_path / "source.json").read_bytes()).hexdigest()
    assert meta["source_sha256"] == expected_sha
    assert meta["contract_version"] == "1.0.0"
    assert meta["dq_status"] == "passed"
    assert meta["loaded_at"].endswith("Z")


def test_dates_are_converted_to_utc(mini, run_load, query):
    run_load(mini)
    assert query("SELECT created_at FROM merge_requests WHERE iid = 2") == [
        ("2026-01-05T09:00:00Z",)
    ]


def test_unknown_stays_separate(mini, run_load, query):
    run_load(mini)
    assert query(
        "SELECT username, classification_basis FROM actors"
        " WHERE actor_type = 'unknown' ORDER BY actor_id"
    ) == [
        ("ci-bot", "users.actor_type=unknown"),
        ("ghost-bot", "default:missing_marking"),
    ]


@pytest.mark.parametrize("view", ["v_mr_lines", "v_file_changes"])
def test_view_totals_match_hand_calculation(mini, run_load, query, view):
    run_load(mini)
    assert dict(query(BY_TYPE.format(view))) == {"ai_agent": 550, "human": 250, "unknown": 200}


def test_releases_and_unreleased(mini, run_load, query):
    run_load(mini)
    rows = query(
        "SELECT COALESCE(release_tag, 'unreleased'), COUNT(*), SUM(changed_lines)"
        " FROM v_mr_lines WHERE state = 'merged' GROUP BY release_tag"
    )
    assert sorted(rows) == [("unreleased", 2, 250), ("v1.0.0", 3, 250), ("v1.1.0", 2, 500)]


def test_new_snapshot_updates_and_removes_files(mini, run_load, query):
    run_load(mini)
    mr = next(m for m in mini["merge_requests"] if m["iid"] == 5)
    mr["files"] = ["web/ui.tsx"]
    mini["diffs"] = [d for d in mini["diffs"] if (d["mr_iid"], d["file_path"]) != (5, "src/b.py")]
    next(d for d in mini["diffs"] if d["mr_iid"] == 5)["added_lines"] = 61
    run_load(mini)
    assert query("SELECT file_path, added_lines FROM v_file_changes WHERE mr_iid = 5") == [
        ("web/ui.tsx", 61)
    ]


def test_missing_mr_is_kept_with_warning_until_reload(mini, run_load, query):
    run_load(mini)
    remove_mr(mini, 10)
    assert any("merge_requests" in w for w in run_load(mini)["warnings"])
    assert query("SELECT COUNT(*) FROM merge_requests") == [(10,)]
    assert run_load(mini, reload=True)["warnings"] == []
    assert query("SELECT COUNT(*) FROM merge_requests") == [(9,)]


@pytest.mark.parametrize("reload", [False, True])
def test_failed_check_leaves_db_untouched(mini, run_load, dump, tmp_path, reload):
    run_load(mini)
    before = dump()
    mini["diffs"][0]["added_lines"] = -1
    with pytest.raises(DataQualityError):
        run_load(mini, reload=reload)
    assert dump() == before
    report = json.loads((tmp_path / "dq_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "failed"


def test_cli_reports_key_conflict_and_keeps_db(mini, run_load, dump, tmp_path, db_path, capsys):
    run_load(mini)
    before = dump()
    remove_mr(mini, 10)
    # новый MR получил id записи, которая осталась в БД
    mini["merge_requests"][0]["id"] = 9010
    source = tmp_path / "conflict.json"
    source.write_text(json.dumps(mini), encoding="utf-8")
    args = ["--source", str(source), "--db", str(db_path), "--report", str(tmp_path / "r.json")]
    assert main(args) == 1
    assert "--reload" in capsys.readouterr().err
    assert dump() == before
    assert main([*args, "--reload"]) == 0
