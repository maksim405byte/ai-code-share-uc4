"""Compare all UC-3 golden metric values with the production calculation core."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from core.effectiveness import compute_effectiveness
from core.effectiveness_models import (
    DiscussionNote,
    DiscussionThread,
    EffectivenessMR,
    PipelineResult,
)

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/raw/dataset_case_effectiveness_2.json"
GOLDEN = ROOT / "tests/golden/effectiveness_expected_v1.json"


def _production_inputs(data: dict):
    users = {user["id"]: user for user in data["users"]}
    raw_mrs = {mr["iid"]: mr for mr in data["merge_requests"]}

    mrs = []
    for raw in data["merge_requests"]:
        author_id = raw.get("author", {}).get("id")
        user = users.get(author_id, {})
        mrs.append(EffectivenessMR(
            project_id=raw["project_id"],
            iid=raw["iid"],
            state=raw["state"],
            created_at=datetime.fromisoformat(raw["created_at"].replace("Z", "+00:00")),
            author_id=author_id,
            actor_type=user.get("actor_type"),
            role=user.get("role"),
            release_tag=raw.get("release_tag"),
        ))

    discussions = []
    for raw in data.get("discussions", []):
        mr = raw_mrs[raw["mr_iid"]]
        notes = tuple(DiscussionNote(
            system=note.get("system", False),
            resolvable=note.get("resolvable", False),
            resolved=note.get("resolved", False),
            resolved_by=(note.get("resolved_by") or {}).get("id")
            if isinstance(note.get("resolved_by"), dict) else None,
        ) for note in raw.get("notes", []))
        discussions.append(DiscussionThread(
            mr_key=(mr["project_id"], mr["iid"]),
            discussion_id=str(raw["id"]),
            notes=notes,
            individual_note=raw.get("individual_note", False),
        ))

    pipelines = []
    for raw in data.get("pipelines", []):
        mr = raw_mrs[raw["mr_iid"]]

        def status(field: str) -> str:
            value = raw.get(field)
            return value if value in {"success", "failed", "not_configured"} else "missing"

        pipelines.append(PipelineResult(
            mr_key=(mr["project_id"], mr["iid"]),
            lint=status("lint_status"),
            tests=status("test_status"),
            sast=status("sast_status"),
        ))
    return mrs, discussions, pipelines


def _assert_metrics_match(reference: dict, production: dict) -> int:
    checked = 0
    for metric in (f"E{i}" for i in range(1, 9)):
        expected = reference["metrics"][metric]
        actual = production["metrics"][metric]
        assert actual["numerator"] == expected["numerator"], metric
        assert actual["denominator"] == expected["denominator"], metric
        expected_value = expected["value"]
        actual_value = actual["value"]
        if expected_value is None:
            assert actual_value is None, metric
        else:
            assert actual_value == pytest.approx(expected_value / 100, abs=1e-8), metric
        checked += 1
    return checked


def test_all_208_uc3_golden_values_match_production_core():
    data = json.loads(RAW.read_text(encoding="utf-8"))
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    mrs, discussions, pipelines = _production_inputs(data)

    groupings = {
        "actor_type": golden["groups"],
        "author": {row["actor_id"]: row for row in golden["actors"]},
        "role": {row["role"]: row for row in golden["roles"]},
        "project": {row["project_id"]: row for row in golden["projects"]},
    }

    checked = 0
    for group_by, expected_groups in groupings.items():
        report = compute_effectiveness(
            mrs, discussions=discussions, pipelines=pipelines, group_by=group_by,
        )
        actual_groups = {row["key"]: row for row in report["groups"]}
        assert set(actual_groups) == set(expected_groups)
        for key, expected in expected_groups.items():
            checked += _assert_metrics_match(expected, actual_groups[key])

    assert checked == 208
