import json
import unittest
from datetime import datetime, timedelta, timezone

from core.metadata import build_report_run
from core.metrics import compare_coverage, compute_file_share, compute_share
from core.models import NormalizedFileChange, NormalizedMR, NormalizedRelease, ReportContext
from core.reports import build_release_report, build_trend
from core.scopes import ScopeParams
from core.trace import explain


UTC_TIME = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)


class ReportMetadataTests(unittest.TestCase):
    def setUp(self):
        self.mrs = [NormalizedMR(10, 1, "merged", 7, 3, "ai_agent", "v2", merged_at=UTC_TIME)]
        self.files = [NormalizedFileChange(10, 1, "main.py", 7, 3)]
        self.releases = [NormalizedRelease("v2", UTC_TIME)]
        local = UTC_TIME.astimezone(timezone(timedelta(hours=3)))
        self.context = ReportContext("input-v2", "AB" * 32, local)
        self.provenance = {
            "contract_version": "input-v2",
            "dataset_sha256": "ab" * 32,
            "calculated_at": UTC_TIME.isoformat(),
        }

    def test_context_is_explicit_and_preserves_every_calculated_result(self):
        for calculate, args, kwargs in (
            (compute_share, (self.mrs,), {}),
            (compute_file_share, (self.mrs,), {"file_changes": self.files}),
            (explain, (self.mrs,), {"file_changes": self.files}),
            (build_release_report, (self.mrs,), {"file_changes": self.files, "release_tag": "v2"}),
            (build_trend, (self.mrs, self.releases), {}),
        ):
            with self.subTest(calculate=calculate):
                implicit = calculate(*args, **kwargs)
                self.assertEqual(implicit, calculate(*args, **kwargs, context=None))
                self.assertEqual(implicit["meta"]["metric_version"], "1.0.0")
                self.assertEqual(implicit["meta"]["report_schema_version"], "0.1.0")
                self.assertTrue(self.provenance.keys().isdisjoint(implicit["meta"]))
                explicit = calculate(*args, **kwargs, context=self.context)
                self.assertEqual(explicit, calculate(*args, **kwargs, context=self.context))
                self.assertEqual(explicit, {**implicit, "meta": {**implicit["meta"], **self.provenance}})
                self.assertEqual(explicit, json.loads(json.dumps(explicit, allow_nan=False)))

    def test_comparison_forwards_the_same_context_to_both_scopes(self):
        for metric in ("M1", "M4"):
            result = compare_coverage(
                self.mrs, metric=metric, file_changes=self.files, context=self.context,
                scope=ScopeParams(project_ids=(10,), merged_from=UTC_TIME),
            )
            for coverage, report in result.items():
                with self.subTest(metric=metric, coverage=coverage):
                    self.assertEqual(report["meta"]["scope"]["coverage"], coverage)
                    self.assertEqual(report["meta"]["scope"]["project_ids"], [10])
                    self.assertEqual(report["meta"]["scope"]["merged_from"], UTC_TIME.isoformat())
                    self.assertEqual({name: report["meta"][name] for name in self.provenance}, self.provenance)
                    self.assertEqual(build_report_run(report)["coverage"], coverage)

    def test_rejects_malformed_context(self):
        for version, sha, date, message in (
            (" ", "a" * 64, UTC_TIME, "contract_version"),
            ("input-v2", "a" * 63, UTC_TIME, "dataset_sha256"),
            ("input-v2", "g" * 64, UTC_TIME, "dataset_sha256"),
            ("input-v2", "a" * 64, UTC_TIME.replace(tzinfo=None), "calculated_at"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    ReportContext(version, sha, date)

    def test_report_run_copies_effective_scope_and_inherits_context(self):
        release = build_release_report(
            self.mrs, release_tag="v2", file_changes=self.files, context=self.context,
            scope=ScopeParams(coverage="all", project_ids=(10,), release_tags=("v2", "v3")),
        )
        run = build_report_run(release)
        self.assertEqual(run, build_report_run(release, context=self.context))
        self.assertEqual(run["report_kind"], "release_report")
        self.assertEqual(run["coverage"], "all")
        self.assertEqual(run["parameters"], {"release_tag": "v2"})
        self.assertEqual(run["meta"], release["meta"])
        self.assertEqual(run["meta"]["scope"]["release_tags"], ["v2"])
        self.assertEqual(run, json.loads(json.dumps(run, allow_nan=False)))
        run["meta"]["scope"]["project_ids"].append(20)
        self.assertEqual(release["meta"]["scope"]["project_ids"], [10])

    def test_other_run_kinds_and_context_supplied_at_build_time(self):
        for report_kind, report in (
            ("share", compute_share(self.mrs)),
            ("file_share", compute_file_share(self.mrs, file_changes=self.files)),
            ("trend", build_trend(self.mrs, self.releases)),
            ("explain", explain(self.mrs, file_changes=self.files, actor_type="human")),
        ):
            with self.subTest(report_kind=report_kind):
                run = build_report_run(report)
                self.assertEqual(run["report_kind"], report_kind)
                self.assertEqual(run["coverage"], "merged")
                self.assertEqual(run["parameters"], {"actor_type": "human"} if report_kind == "explain" else {})
                self.assertTrue(self.provenance.keys().isdisjoint(run["meta"]))
                supplied = build_report_run(report, context=self.context)
                self.assertEqual(supplied["meta"], {**report["meta"], **self.provenance})
                self.assertTrue(self.provenance.keys().isdisjoint(report["meta"]))

    def test_report_run_rejects_conflicting_context_and_unsupported_input(self):
        report = compute_share(self.mrs, context=self.context)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            build_report_run(report, context=ReportContext("different", "ab" * 32, UTC_TIME))
        with self.assertRaisesRegex(ValueError, "one side"):
            build_report_run(compare_coverage(self.mrs))
        with self.assertRaisesRegex(ValueError, "versions"):
            build_report_run({"meta": {"scope": {"coverage": "all"}}, "totals": {}})
        with self.assertRaisesRegex(ValueError, "scope"):
            build_report_run({"meta": {key: value for key, value in report["meta"].items() if key != "scope"}})
        with self.assertRaisesRegex(ValueError, "Unknown report kind"):
            build_report_run({"meta": report["meta"]})


if __name__ == "__main__":
    unittest.main()
