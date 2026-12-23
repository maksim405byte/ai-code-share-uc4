import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import product

from core.metrics import compare_coverage, compute_file_share, compute_share
from core.models import NormalizedFileChange, NormalizedMR
from core.scopes import ScopeParams
from core.trace import explain


START = datetime(2026, 3, 10, tzinfo=timezone.utc)
END = START + timedelta(days=1)


class TraceAndCoverageTests(unittest.TestCase):
    def setUp(self):
        self.mrs = [
            NormalizedMR(1, 7, "merged", 7, 3, "ai_agent", "alpha", "apps", 11, "Backend",
                         merged_at=START, mr_id=701),
            NormalizedMR(1, 8, "merged", 2, 4, "human", "alpha", "apps", 22, "Reviewer",
                         merged_at=END, mr_id=702),
            NormalizedMR(1, 9, "opened", 0, 3, "other", None, "apps"),
            NormalizedMR(2, 7, "merged", 0, 1, "human", None, "services", 22, "Reviewer",
                         merged_at=START),
            NormalizedMR(2, 8, "merged", 0, 0, merged_at=START),
            NormalizedMR(2, 9, "merged", 0, 0, merged_at=START),
        ]
        self.files = [
            NormalizedFileChange(1, 7, "lib/A.PY", 5, 1),
            NormalizedFileChange(1, 7, "lib/B.py", 2, 2),
            NormalizedFileChange(1, 8, "lib/A.PY", 2, 4),
            NormalizedFileChange(1, 9, "lib/A.PY", 0, 3),
            NormalizedFileChange(1, 9, "lib/B.py", 0, 0),
            NormalizedFileChange(2, 7, "lib/A.PY", 0, 1),
            NormalizedFileChange(2, 8, ".env", 0, 0),
        ]

    def test_trace_matches_aggregate_totals_groups_and_row_sums(self):
        scopes = (
            ScopeParams(), ScopeParams(coverage="all"),
            ScopeParams(coverage="all", merged_from=START, merged_to=END),
            ScopeParams(project_ids=(42,)),
        )
        for metric, scope, actor_type in product(
            ("M1", "M2", "M3"), scopes, (None, "ai_agent", "human", "unknown")
        ):
            dimensions = (None, "release", "project", "project_group", "author", "role", "mr")
            if metric != "M3":
                dimensions += ("file", "extension")
            for group_by in dimensions:
                with self.subTest(metric=metric, scope=scope, actor_type=actor_type, group_by=group_by):
                    options = dict(metric=metric, scope=scope, group_by=group_by)
                    aggregate = compute_share(self.mrs, file_changes=self.files, **options)
                    trace = explain(self.mrs, file_changes=self.files, actor_type=actor_type, **options)
                    self.assertEqual(trace["meta"], aggregate["meta"])
                    self.assertEqual(trace["actor_type"], actor_type)
                    self.assert_ratio(trace, aggregate["totals"], actor_type, trace["rows"])
                    self.assertEqual(len(trace["groups"]), len(aggregate["groups"]))
                    for traced, group in zip(trace["groups"], aggregate["groups"]):
                        self.assertEqual(traced["key"], group["key"])
                        group_rows = [row for row in trace["rows"] if row["group_key"] == group["key"]]
                        self.assert_ratio(traced, group, actor_type, group_rows)

    def assert_ratio(self, trace, aggregate, actor_type, rows):
        self.assertEqual(trace["denominator"], aggregate["measure_value"])
        if actor_type is None:
            selected = aggregate
            expected_share = 100.0 if aggregate["measure_value"] else None
        else:
            selected = aggregate["categories"][actor_type]
            expected_share = selected["share"]
        self.assertEqual(trace["numerator"], selected["measure_value"])
        self.assertEqual(trace["share"], expected_share)
        self.assertEqual(sum(row["contribution"] for row in rows), trace["numerator"])
        for field in ("added_lines", "removed_lines", "churn_lines"):
            self.assertEqual(sum(row[field] for row in rows), selected[field])

    def test_m3_single_row_per_mr_and_no_fabricated_ids(self):
        trace = explain(
            iter(self.mrs), file_changes=iter(self.files), metric="M3", scope=ScopeParams(coverage="all")
        )
        self.assertEqual(trace["numerator"], 6)
        self.assertEqual(len({(row["project_id"], row["iid"]) for row in trace["rows"]}), 6)
        self.assertEqual(trace["rows"][0]["mr_id"], 701)
        self.assertEqual(len(trace["rows"][0]["files"]), 2)
        self.assertEqual(trace["rows"][0]["contribution"], 1)
        self.assertEqual(trace["rows"][2]["actor_type"], "unknown")
        self.assertIsNone(trace["rows"][2]["mr_id"])
        self.assertEqual(trace["rows"][-1]["files"], [])
        self.assertEqual(json.loads(json.dumps(trace, allow_nan=False)), trace)
        for dimension in ("file", "extension"):
            with self.assertRaisesRegex(ValueError, "M3 does not support"):
                explain(self.mrs, file_changes=self.files, metric="M3", group_by=dimension)
        with self.assertRaisesRegex(ValueError, "Unknown actor_type"):
            explain(self.mrs, file_changes=self.files, actor_type="other")

    def test_line_trace_keeps_file_counts_and_zero_m2_contribution(self):
        trace = explain(self.mrs, file_changes=self.files, metric="M2", actor_type="human")
        row = next(row for row in trace["rows"] if row["project_id"] == 2)
        self.assertEqual(row, {
            "project_id": 2, "mr_id": None, "iid": 7, "actor_type": "human",
            "file_path": "lib/A.PY", "added_lines": 0, "removed_lines": 1,
            "churn_lines": 1, "contribution": 0, "group_key": None,
        })

    def test_m4_positive_churn_exact_combinations_and_project_file_keys(self):
        merged = compute_file_share(self.mrs, file_changes=self.files)
        report = compute_file_share(self.mrs, file_changes=self.files, scope=ScopeParams(coverage="all"))
        self.assertEqual(report["file_count"], 3)
        self.assertEqual(report["mixed_file_count"], 1)
        self.assertEqual(merged["categories"]["unknown"]["file_count"], 0)
        self.assertEqual(
            {category: values["file_count"] for category, values in report["categories"].items()},
            {"ai_agent": 2, "human": 2, "unknown": 1},
        )
        self.assertAlmostEqual(sum(values["share"] for values in report["categories"].values()), 500 / 3)
        self.assertEqual(
            {tuple(combination["actor_types"]): combination["file_count"] for combination in report["combinations"]},
            {("ai_agent", "human", "unknown"): 1, ("ai_agent",): 1, ("human",): 1},
        )
        self.assertAlmostEqual(sum(group["share"] for group in report["combinations"]), 100)
        files = {(file["key"]["project_id"], file["key"]["file_path"]): file for file in report["files"]}
        self.assertEqual([row["mr_id"] for row in files[1, "lib/A.PY"]["changes"]], [701, 702, None])
        self.assertEqual(files[2, "lib/A.PY"]["actor_types"], ["human"])
        self.assertEqual(files[1, "lib/B.py"]["actor_types"], ["ai_agent"])
        self.assertEqual(files[1, "lib/B.py"]["changes"][-1]["churn_lines"], 0)
        self.assertNotIn((2, ".env"), files)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_empty_file_share_and_null_denominator(self):
        for records, files, scope in (
            ([], [], ScopeParams()),
            (self.mrs, self.files, ScopeParams(project_ids=())),
            (self.mrs, self.files, ScopeParams(mr_keys=((2, 8),))),
            (self.mrs, self.files, ScopeParams(coverage="all", mr_keys=((1, 9), (2, 8)), project_ids=(2,))),
        ):
            with self.subTest(scope=scope):
                report = compute_file_share(records, file_changes=files, scope=scope)
                self.assertEqual(report["file_count"], 0)
                self.assertEqual(report["files"], [])
                self.assertEqual(report["combinations"], [])
                self.assertEqual(report["mixed_file_count"], 0)
                for category in report["categories"].values():
                    self.assertEqual(category, {"file_count": 0, "share": None})

    def test_trace_and_file_share_reject_invalid_data_outside_the_scope(self):
        for calculation in (explain, compute_file_share):
            for records, changes, message in (
                ([*self.mrs, self.mrs[2]], self.files, "Duplicate MR key"),
                (self.mrs, [*self.files, self.files[3]], "Duplicate file change"),
                (self.mrs, [*self.files, replace(self.files[3], project_id=30)], "unknown MR key"),
                (self.mrs, self.files[:3] + self.files[4:], "File line totals"),
            ):
                with self.subTest(calculation=calculation, message=message):
                    with self.assertRaisesRegex(ValueError, message):
                        calculation(records, file_changes=changes)

    def test_compare_coverage_uses_same_scope_and_reuses_all_metrics(self):
        scope = ScopeParams(coverage="all", project_ids=(1,), roles=("Backend", None))
        for metric in ("M1", "M2", "M3", "M4"):
            with self.subTest(metric=metric):
                comparison = compare_coverage(iter(self.mrs), scope=scope, metric=metric, file_changes=iter(self.files))
                for coverage in ("merged", "all"):
                    effective = replace(scope, coverage=coverage)
                    expected = (
                        compute_file_share(self.mrs, scope=effective, file_changes=self.files)
                        if metric == "M4" else
                        compute_share(self.mrs, scope=effective, metric=metric, file_changes=self.files)
                    )
                    self.assertEqual(comparison[coverage], expected)
        with self.assertRaisesRegex(ValueError, "required for M4"):
            compare_coverage(self.mrs, metric="M4")
        with self.assertRaisesRegex(ValueError, "does not support group_by"):
            compare_coverage(self.mrs, group_by="file", metric="M4", file_changes=self.files)


if __name__ == "__main__":
    unittest.main()
