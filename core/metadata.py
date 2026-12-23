"""Versioned calculation metadata and a draft report_runs record."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .models import ReportContext

METRIC_VERSION = "1.0.0"
REPORT_SCHEMA_VERSION = "0.1.0"


def _context_fields(context: ReportContext) -> dict[str, str]:
    return {
        "contract_version": context.contract_version,
        "dataset_sha256": context.dataset_sha256,
        "calculated_at": context.calculated_at.isoformat(),
    }


def _version_metadata(context: ReportContext | None) -> dict[str, str]:
    return {
        "metric_version": METRIC_VERSION,
        "report_schema_version": REPORT_SCHEMA_VERSION,
        **({} if context is None else _context_fields(context)),
    }


def build_report_run(
    report: Mapping[str, Any],
    *,
    context: ReportContext | None = None,
) -> dict[str, Any]:
    """Prepare a JSON-ready record for one report and its effective scope."""
    meta = report.get("meta")
    if not isinstance(meta, Mapping):
        raise ValueError("A report with metadata is required; pass one side of a coverage comparison")
    if not {"metric_version", "report_schema_version", "metric", "measure"}.issubset(meta):
        raise ValueError("Report metadata must contain versions, metric and measure")
    scope = meta.get("scope")
    if not isinstance(scope, Mapping) or scope.get("coverage") not in ("merged", "all"):
        raise ValueError("Report metadata must contain a scope with coverage")

    parameters = {}
    if "release_tag" in report:
        report_kind = "release_report"
        parameters["release_tag"] = report["release_tag"]
    elif "actor_type" in report:
        report_kind = "explain"
        parameters["actor_type"] = report["actor_type"]
    elif "points" in report:
        report_kind = "trend"
    elif "file_count" in report:
        report_kind = "file_share"
    elif "totals" in report:
        report_kind = "share"
    else:
        raise ValueError("Unknown report kind")

    run_meta = deepcopy(dict(meta))
    if context is not None:
        supplied = _context_fields(context)
        if any(name in run_meta and run_meta[name] != value for name, value in supplied.items()):
            raise ValueError("ReportContext conflicts with the report metadata")
        run_meta.update(supplied)
    return {
        "report_kind": report_kind,
        "coverage": scope["coverage"],
        "meta": run_meta,
        "parameters": deepcopy(parameters),
    }
