import hashlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.metrics import compare_coverage, compute_file_share, compute_share
from core.models import NormalizedFileChange, NormalizedMR, NormalizedRelease, ReportContext
from core.reports import build_release_report, build_trend
from core.repository import SQLiteRepository
from core.scopes import ScopeParams
from core.trace import explain
from etl import db
from etl.classify import reclassify
from etl.config import DEFAULT_SOURCE
from etl.load import load


CALCULATED_AT = datetime(2026, 5, 2, 12, 0, tzinfo=timezone(timedelta(hours=3)))
MINI_SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "mini.json"


@pytest.fixture(scope="module")
def loaded_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("u2-repository") / "uc-4-test.db"
    load(DEFAULT_SOURCE, path, report_path=None)
    return path


@pytest.fixture(scope="module")
def snapshot(loaded_db):
    return SQLiteRepository(loaded_db).read_snapshot(calculated_at=CALCULATED_AT)


def test_repository_reads_views_releases_and_metadata_without_changing_database(loaded_db, snapshot):
    before = loaded_db.read_bytes()
    repo = SQLiteRepository(loaded_db)
    plain = repo.read_snapshot()
    assert plain.context is None
    assert (plain.mrs, plain.file_changes, plain.releases) == (
        snapshot.mrs, snapshot.file_changes, snapshot.releases
    )
    assert (len(snapshot.mrs), len(snapshot.file_changes), len(snapshot.releases)) == (260, 618, 6)
    assert snapshot.context == ReportContext(
        "1.1.0", hashlib.sha256(DEFAULT_SOURCE.read_bytes()).hexdigest(),
        datetime(2026, 5, 2, 9, tzinfo=UTC),
    )
    assert all(r.released_at.tzinfo is UTC for r in snapshot.releases)
    assert all(mr.merged_at.tzinfo is UTC for mr in snapshot.mrs if mr.merged_at is not None)
    assert any(mr.state == "opened" and mr.merged_at is None for mr in snapshot.mrs)
    assert loaded_db.read_bytes() == before


def test_repository_does_not_create_a_missing_database(tmp_path):
    missing = tmp_path / "absent" / "snapshot.db"
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        SQLiteRepository(missing).read_snapshot()
    assert not missing.parent.exists()


def test_repository_requires_source_metadata_when_context_is_requested(tmp_path):
    path = tmp_path / "empty.db"
    with closing(db.connect(path)) as conn:
        db.apply_schema(conn)
    repo = SQLiteRepository(path)
    assert repo.read_snapshot().context is None
    with pytest.raises(ValueError, match="contract_version, source_sha256"):
        repo.read_snapshot(calculated_at=CALCULATED_AT)


def test_mapped_author_data_reflects_reclassification_in_a_new_snapshot(tmp_path):
    path = tmp_path / "mini.db"
    load(MINI_SOURCE, path, report_path=None)
    repo = SQLiteRepository(path)
    original = repo.read_snapshot()
    assert original.mrs[0] == NormalizedMR(
        10, 1, "merged", 120, 30, "ai_agent", "v1.0.0", "demo", 2, "Backend",
        datetime(2026, 1, 3, 10, tzinfo=UTC), "MR 1", "AI Backend", 9001,
    )
    assert original.file_changes[0] == NormalizedFileChange(10, 1, "src/a.py", 80, 20)
    assert original.releases[0] == NormalizedRelease("v1.0.0", datetime(2026, 1, 10, 12, tzinfo=UTC))
    with closing(db.connect(path)) as conn:
        assert reclassify(conn, 2, "human", "U2 repository integration test")
    updated = repo.read_snapshot()
    assert original.mrs[0].actor_type == "ai_agent"
    assert updated.mrs[0].actor_type == "human"
    assert updated.file_changes == original.file_changes


@pytest.mark.parametrize(("metric", "coverage", "expected"), [
    ("M1", "merged", (49245, 20452, 1045, 70742)),
    ("M2", "merged", (32254, 12978, 604, 45836)),
    ("M3", "merged", (90, 34, 2, 126)),
    ("M1", "all", (95932, 41867, 5897, 143696)),
])
def test_repository_preserves_core_benchmarks(snapshot, metric, coverage, expected):
    report = compute_share(
        snapshot.mrs, metric=metric, scope=ScopeParams(coverage=coverage), context=snapshot.context
    )
    totals = report["totals"]
    values = tuple(totals["categories"][actor]["measure_value"] for actor in ("ai_agent", "human", "unknown"))
    assert (*values, totals["measure_value"]) == expected
    assert report["meta"]["contract_version"] == snapshot.context.contract_version
    assert report["meta"]["dataset_sha256"] == snapshot.context.dataset_sha256
    assert report["meta"]["calculated_at"] == "2026-05-02T09:00:00+00:00"


def test_file_and_extension_benchmarks_and_trace(snapshot):
    files = compute_share(snapshot.mrs, group_by="file", file_changes=snapshot.file_changes)["groups"]
    extensions = compute_share(snapshot.mrs, group_by="extension", file_changes=snapshot.file_changes)["groups"]
    assert len(files) == 43
    api, = (row for row in files if row["key"] == {"project_id": 105, "file_path": "mobile/src/api.ts"})
    assert (api["churn_lines"], api["categories"]["ai_agent"]["churn_lines"]) == (6642, 4294)
    assert {row["key"]: row["churn_lines"] for row in extensions} == {
        "py": 24215, "sql": 12799, "ts": 11568, "tsx": 22160,
    }
    trace = explain(snapshot.mrs, file_changes=snapshot.file_changes, scope=ScopeParams(mr_keys=((103, 1),)))
    assert trace["denominator"] == 307
    assert {row["mr_id"] for row in trace["rows"]} == {5001}
    assert tuple(sum(row[key] for row in trace["rows"]) for key in ("added_lines", "removed_lines")) == (211, 96)


def test_m4_benchmarks_for_both_coverages(snapshot):
    comparison = compare_coverage(snapshot.mrs, metric="M4", file_changes=snapshot.file_changes)
    for coverage, expected in (("merged", (43, 41, 31, 4, 12, 2, 29)), ("all", (44, 44, 35, 19, 7, 0, 37))):
        report = comparison[coverage]
        assert report == compute_file_share(
            snapshot.mrs, file_changes=snapshot.file_changes, scope=ScopeParams(coverage=coverage)
        )
        exact = {tuple(value["actor_types"]): value["file_count"] for value in report["combinations"]}
        counts = tuple(report["categories"][actor]["file_count"] for actor in ("ai_agent", "human", "unknown"))
        assert (report["file_count"], *counts, exact.get(("ai_agent",), 0),
                exact.get(("human",), 0), report["mixed_file_count"]) == expected


def test_release_and_trend_benchmarks(snapshot):
    trend = build_trend(snapshot.mrs, snapshot.releases, scope=ScopeParams(coverage="all"), context=snapshot.context)
    assert trend["meta"]["scope"]["coverage"] == "merged"
    assert [(p["release_tag"], p["mr_count"], p["churn_lines"]) for p in trend["points"]] == [
        ("v1.1.0", 15, 8529), ("v1.2.0", 12, 6316), ("v1.3.0", 23, 12844),
        ("v1.4.0", 22, 12672), ("v1.5.0", 26, 14089), ("v1.6.0", 15, 9951),
        ("unreleased", 13, 6341),
    ]
    report = build_release_report(snapshot.mrs, release_tag="v1.3.0", file_changes=snapshot.file_changes)
    assert report["totals"]["churn_lines"] == 12844
    assert round(report["totals"]["categories"]["ai_agent"]["share"], 2) == 82.56
