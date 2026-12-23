import hashlib
import json

import pytest

from etl import db
from etl.classify import reclassify
from etl.config import CONTRACT_VERSION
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
    assert meta["contract_version"] == CONTRACT_VERSION
    assert (meta["dq_status"], meta["dq_warning_count"]) == ("passed", "0")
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


def change_snapshot(data: dict) -> None:
    """Новый срез: переименован тег, пропали релиз, проект, пользователь и их MR."""
    data["releases"] = [{**data["releases"][0], "tag": "v1.0.1"}]
    for mr in data["merge_requests"]:
        tag = mr.pop("release_tag", None)
        if tag == "v1.0.0":
            mr["release_tag"] = "v1.0.1"
    for iid in (3, 5, 7, 10):  # все MR проекта 11
        remove_mr(data, iid)
    data["projects"] = [p for p in data["projects"] if p["id"] != 11]
    data["users"] = [u for u in data["users"] if u["id"] not in (4, 5)]


@pytest.mark.parametrize("reload", [False, True])
def test_new_snapshot_equals_fresh_load(mini, run_load, dump, query, db_path, reload):
    run_load(mini)
    change_snapshot(mini)
    summary = run_load(mini, reload=reload)
    after_update = dump(*DATA_TABLES)
    meta = dict(query("SELECT key, value FROM meta"))
    assert meta["source_sha256"] == summary["source_sha256"]
    assert any("Удалены" in w for w in summary["warnings"])

    db_path.unlink()
    run_load(mini)
    assert dump(*DATA_TABLES) == after_update


def test_manual_actor_is_kept_when_missing_from_snapshot(mini, run_load, query, db_path):
    run_load(mini)
    conn = db.connect(db_path)
    reclassify(conn, "ci-bot", "ai_agent", "Подтверждено")
    conn.close()
    change_snapshot(mini)
    summary = run_load(mini)
    assert any("ci-bot" in w for w in summary["warnings"])
    assert query("SELECT actor_type, is_manual FROM actors WHERE actor_id = 4") == [("ai_agent", 1)]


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
    # два MR обменялись id: upsert по (project_id, iid) не может применить это построчно
    first, second = mini["merge_requests"][:2]
    first["id"], second["id"] = second["id"], first["id"]
    source = tmp_path / "conflict.json"
    source.write_text(json.dumps(mini), encoding="utf-8")
    args = ["--source", str(source), "--db", str(db_path), "--report", str(tmp_path / "r.json")]
    assert main(args) == 1
    assert "--reload" in capsys.readouterr().err
    assert dump() == before
    assert main([*args, "--reload"]) == 0


NO_AUTHOR = {
    "null": lambda m: m.update(author=None),
    "missing key": lambda m: m.pop("author"),
    "not in users": lambda m: m.update(author={"id": 999}),
}


@pytest.mark.parametrize("case", NO_AUTHOR)
def test_mr_without_known_author_goes_to_unknown(mini, run_load, query, dump, case):
    NO_AUTHOR[case](next(m for m in mini["merge_requests"] if m["iid"] == 1))
    summary = run_load(mini)
    assert any("«неизвестно»" in w for w in summary["warnings"])
    assert query("SELECT author_id, actor_type FROM v_mr_lines WHERE mr_iid = 1") == [
        (0, "unknown")
    ]
    # 150 строк MR 1 перешли от AI к «неизвестно»; остальное как в mini.json
    assert dict(query(BY_TYPE.format("v_file_changes"))) == {
        "ai_agent": 400,
        "human": 250,
        "unknown": 350,
    }
    assert query(
        "SELECT username, actor_type, classification_basis FROM actors WHERE actor_id = 0"
    ) == [("unknown-author", "unknown", "default:missing_author")]
    assert dict(query("SELECT key, value FROM meta"))["dq_warning_count"] == "1"

    before = dump()
    assert run_load(mini)["changed_rows"] == 0
    assert dump() == before
    run_load(mini, reload=True)
    assert dump("actors", "merge_requests", "mr_changes") == {
        t: rows for t, rows in before.items() if t in ("actors", "merge_requests", "mr_changes")
    }


def test_service_actor_disappears_when_author_is_set(mini, run_load, query):
    mr = next(m for m in mini["merge_requests"] if m["iid"] == 1)
    original = dict(mr["author"])
    mr["author"] = None
    run_load(mini)
    assert query("SELECT COUNT(*) FROM actors WHERE actor_id = 0") == [(1,)]
    mr["author"] = original
    assert run_load(mini)["rows"]["actors"] == 5
    assert query("SELECT COUNT(*) FROM actors WHERE actor_id = 0") == [(0,)]


def test_no_service_actor_when_all_authors_are_known(mini, run_load):
    assert run_load(mini)["rows"]["actors"] == 5


def test_other_broken_references_still_reject_the_load(mini, run_load):
    next(m for m in mini["merge_requests"] if m["iid"] == 1)["project_id"] = 999
    with pytest.raises(DataQualityError):
        run_load(mini)
