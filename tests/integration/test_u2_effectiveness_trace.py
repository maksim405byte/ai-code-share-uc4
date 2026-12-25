import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from core.effectiveness import (
    EFFECTIVENESS_METRICS,
    compute_effectiveness,
    explain_effectiveness,
)
from core.effectiveness_repository import SQLiteEffectivenessRepository
from etl.load import load

ROOT = Path(__file__).resolve().parents[2]
MINI = ROOT / "tests/fixtures/mini_fr4.json"
RAW = ROOT / "data/raw/dataset_case_effectiveness_2.json"
GOLDEN = ROOT / "tests/golden/effectiveness_expected_v1.json"


@pytest.fixture(scope="module")
def etl_snapshots(tmp_path_factory):
    directory = tmp_path_factory.mktemp("effectiveness-trace")
    snapshots = {}
    for label, source in (("mini", MINI), ("raw", RAW)):
        db = directory / f"{label}.db"
        load(source, db, directory / f"{label}-dq.json")
        snapshots[label] = SQLiteEffectivenessRepository(db).read_snapshot()
    return snapshots


def _inputs(snapshot):
    return {"discussions": snapshot.discussions, "pipelines": snapshot.pipelines}


def test_trace_preserves_notes_exclusions_and_latest_run_from_etl(etl_snapshots):
    snapshot = etl_snapshots["mini"]
    e4 = explain_effectiveness(snapshot.mrs, metric="E4", **_inputs(snapshot))
    e5 = explain_effectiveness(snapshot.mrs, metric="E5", **_inputs(snapshot))
    assert (e4["totals"]["numerator"], e4["totals"]["denominator"]) == (2, 6)
    assert e4["totals"]["coverage"] == {"excluded": 3, "resolved": 4, "unresolved": 2}
    assert (e5["totals"]["numerator"], e5["totals"]["denominator"]) == (1, 4)
    assert e5["totals"]["coverage"] == {"self": 1, "other": 1, "unknown": 2}
    threads = {row["discussion_id"]: row for row in e5["rows"]}
    assert len(threads) == 9
    assert sorted(note["note_id"] for row in threads.values() for note in row["notes"]) == list(range(1, 11))
    assert threads["disc-4"]["exclusion_reason"] == "individual_note"
    assert threads["disc-6"]["resolver_status"] == "unknown"
    assert threads["disc-7"]["resolver_status"] == "ambiguous"
    assert threads["disc-8"]["notes"] == []

    tests = explain_effectiveness(snapshot.mrs, metric="E7", **_inputs(snapshot))["rows"]
    by_iid = {row["iid"]: row for row in tests}
    assert (by_iid[3]["status"], by_iid[3]["run_seq"], by_iid[3]["has_pipeline"]) == ("failed", 2, True)
    assert (by_iid[4]["status"], by_iid[4]["run_seq"], by_iid[4]["has_pipeline"]) == ("missing", None, False)


@pytest.mark.parametrize("label", ["mini", "raw"])
def test_trace_reconciles_every_etl_group_and_preserves_raw_golden(etl_snapshots, label):
    snapshot = etl_snapshots[label]
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    references = {
        "actor_type": golden["groups"],
        "author": {row["actor_id"]: row for row in golden["actors"]},
        "role": {row["role"]: row for row in golden["roles"]},
        "project": {row["project_id"]: row for row in golden["projects"]},
    }
    checked = 0
    for group_by, expected_groups in references.items():
        report = compute_effectiveness(snapshot.mrs, group_by=group_by, **_inputs(snapshot))
        if label == "raw":
            assert {group["key"] for group in report["groups"]} == expected_groups.keys()
        for metric in EFFECTIVENESS_METRICS:
            trace = explain_effectiveness(snapshot.mrs, metric=metric, group_by=group_by, **_inputs(snapshot))
            assert trace["totals"] == {"mr_count": len(snapshot.mrs), **report["totals"]["metrics"][metric]}
            assert trace["groups"] == [
                {"key": group["key"], "mr_count": group["mr_count"], **group["metrics"][metric]}
                for group in report["groups"]
            ]
            expected_rows = len(snapshot.discussions) if metric in ("E4", "E5") else len(snapshot.mrs)
            assert len(trace["rows"]) == expected_rows

            contributions = defaultdict(Counter)
            for row in trace["rows"]:
                counts = contributions[row["group_key"]]
                counts.update(row["coverage"])
                counts["numerator"] += row["numerator_contribution"]
                counts["denominator"] += row["denominator_contribution"]
            for group in trace["groups"]:
                counts = contributions[group["key"]]
                assert counts["numerator"] == group["numerator"]
                assert counts["denominator"] == group["denominator"]
                assert {status: counts[status] for status in group["coverage"]} == group["coverage"]
                if label == "raw":
                    expected = expected_groups[group["key"]]["metrics"][metric]
                    assert group["numerator"] == expected["numerator"]
                    assert group["denominator"] == expected["denominator"]
                    if expected["value"] is None:
                        assert group["value"] is None
                    else:
                        assert group["value"] * 100 == pytest.approx(expected["value"], abs=5.1e-9, rel=0)
                    checked += 1
    if label == "raw":
        assert checked == 208
