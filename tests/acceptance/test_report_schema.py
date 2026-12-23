"""Отчёты ядра соответствуют contracts/report.schema.json: на это опираются У3 и У4."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from core.metrics import compute_share
from core.models import ReportContext
from core.reports import build_release_report, build_trend
from core.scopes import ScopeParams
from tests.support.pipeline import run_pipeline

ROOT = Path(__file__).resolve().parents[2]
CONTEXT = ReportContext("1.0.0", "a" * 64, datetime(2026, 1, 1, tzinfo=UTC))


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    data = json.loads((ROOT / "tests/fixtures/mini.json").read_text(encoding="utf-8"))
    return run_pipeline(data, tmp_path_factory.mktemp("schema"))


def validate(report, definition=None):
    schema = json.loads((ROOT / "contracts/report.schema.json").read_text(encoding="utf-8"))
    if definition:
        schema = {"$schema": schema["$schema"], "$defs": schema["$defs"],
                  "$ref": f"#/$defs/{definition}"}
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(json.loads(json.dumps(report)))


@pytest.mark.parametrize("context", [None, CONTEXT], ids=["no_context", "context"])
@pytest.mark.parametrize("group_by", [None, "release", "project", "project_group", "author",
                                      "role", "mr", "file", "extension"])
def test_share_report(models, group_by, context):
    mrs, changes, _ = models
    validate(compute_share(mrs, group_by=group_by, file_changes=changes, context=context))


@pytest.mark.parametrize("tag", ["v1.0.0", "unreleased", "v9.9.9"])
def test_release_report(models, tag):
    mrs, changes, _ = models
    validate(build_release_report(mrs, release_tag=tag, file_changes=changes), "release_report")


@pytest.mark.parametrize("coverage", ["merged", "all"])
def test_trend(models, coverage):
    mrs, _, releases = models
    validate(build_trend(mrs, releases, scope=ScopeParams(coverage=coverage)), "trend")
