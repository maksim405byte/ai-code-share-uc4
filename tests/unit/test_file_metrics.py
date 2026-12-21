import json
import unittest
from dataclasses import replace

from core.metrics import compute_share
from core.models import NormalizedFileChange, NormalizedMR
from core.scopes import ScopeParams


class FileMetricsTests(unittest.TestCase):
    def setUp(self):
        self.mrs = [
            NormalizedMR(101, 7, "merged", 9, 5, actor_type="ai_agent"),
            NormalizedMR(104, 7, "merged", 3, 4, actor_type="human"),
            NormalizedMR(101, 8, "merged", 0, 2),
            NormalizedMR(101, 9, "opened", 1, 1),
        ]
        self.changes = [
            NormalizedFileChange(101, 7, "src/api.ts", 7, 3),
            NormalizedFileChange(101, 7, "src/lib.TS", 1, 2),
            NormalizedFileChange(101, 7, "README", 1, 0),
            NormalizedFileChange(104, 7, "src/api.ts", 3, 4),
            NormalizedFileChange(101, 8, "src/api.ts", 0, 2),
            NormalizedFileChange(101, 9, "config/.env", 1, 1),
        ]

    def test_file_key_keeps_equal_paths_in_separate_projects(self):
        report = compute_share(iter(self.mrs), file_changes=iter(self.changes), group_by="file")
        groups = {
            (group["key"]["project_id"], group["key"]["file_path"]): group
            for group in report["groups"]
        }
        self.assertEqual(len(groups), 4)
        api = groups[101, "src/api.ts"]
        self.assertEqual((api["measure_value"], api["mr_count"]), (12, 2))
        self.assertEqual(api["categories"]["ai_agent"]["measure_value"], 10)
        self.assertEqual(api["categories"]["ai_agent"]["share"], 100 * 10 / 12)
        self.assertEqual(api["categories"]["unknown"]["measure_value"], 2)
        self.assertEqual(api["share_of_slice"], 100 * 12 / 23)
        self.assertEqual(groups[104, "src/api.ts"]["measure_value"], 7)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_extension_counts_each_mr_once_per_group(self):
        report = compute_share(self.mrs, file_changes=self.changes, group_by="extension")
        groups = {group["key"]: group for group in report["groups"]}
        self.assertEqual(set(groups), {"ts", None})
        ts = groups["ts"]
        self.assertEqual((ts["measure_value"], ts["mr_count"]), (22, 3))
        self.assertEqual(ts["categories"]["ai_agent"]["mr_count"], 1)
        self.assertEqual(ts["categories"]["ai_agent"]["measure_value"], 13)
        self.assertEqual(groups[None]["measure_value"], 1)
        self.assertEqual(sum(group["mr_count"] for group in groups.values()), 4)
        self.assertEqual(report["totals"]["mr_count"], 3)

    def test_extensions_use_final_lowercase_suffix_of_file_name(self):
        mr = NormalizedMR(101, 7, "merged", 4, 0)
        changes = [
            NormalizedFileChange(101, 7, path, 1, 0)
            for path in ("origin.TAR.GZ", "directory.py/README", ".env", "file.")
        ]
        report = compute_share([mr], file_changes=changes, group_by="extension")
        self.assertEqual(
            {group["key"]: group["measure_value"] for group in report["groups"]},
            {"gz": 1, None: 3},
        )

    def test_line_totals_partition_the_slice_for_both_metrics(self):
        for scope in (ScopeParams(), ScopeParams(coverage="all"), ScopeParams(project_ids=(104,))):
            for metric in ("M1", "M2"):
                base_report = compute_share(self.mrs, metric=metric, scope=scope)
                for group_by in ("file", "extension"):
                    with self.subTest(scope=scope, metric=metric, group_by=group_by):
                        report = compute_share(
                            self.mrs, file_changes=self.changes, group_by=group_by,
                            metric=metric, scope=scope,
                        )
                        totals = report["totals"]
                        self.assertEqual(totals, base_report["totals"])
                        self.assertEqual(report["trace"], base_report["trace"])
                        for field in ("added_lines", "removed_lines", "churn_lines", "measure_value"):
                            self.assertEqual(sum(group[field] for group in report["groups"]), totals[field])
                            for category in ("ai_agent", "human", "unknown"):
                                self.assertEqual(
                                    sum(group["categories"][category][field] for group in report["groups"]),
                                    totals["categories"][category][field],
                                )
                        self.assertAlmostEqual(sum(group["share_of_slice"] for group in report["groups"]), 100)

    def test_zero_added_lines_and_empty_selection(self):
        mr = NormalizedMR(101, 7, "merged", 0, 4)
        change = NormalizedFileChange(101, 7, "src/api.ts", 0, 4)
        report = compute_share([mr], file_changes=[change], group_by="file", metric="M2")
        group = report["groups"][0]
        self.assertEqual((group["measure_value"], group["mr_count"]), (0, 1))
        self.assertIsNone(group["share_of_slice"])
        self.assertIsNone(group["categories"]["unknown"]["share"])
        empty = compute_share([], file_changes=[], group_by="extension")
        self.assertEqual(empty["groups"], [])
        self.assertEqual(empty["totals"]["mr_count"], 0)
        zero_mr = replace(mr, removed_lines=0)
        no_files = compute_share([zero_mr], file_changes=[], group_by="extension")
        self.assertEqual(no_files["groups"], [])
        self.assertEqual(no_files["totals"]["mr_count"], 1)

    def test_unsupported_m3_and_missing_file_input(self):
        for group_by in ("file", "extension"):
            with self.subTest(group_by=group_by):
                with self.assertRaisesRegex(ValueError, "M3 does not support"):
                    compute_share(self.mrs, metric="M3", group_by=group_by, file_changes=self.changes)
                with self.assertRaisesRegex(ValueError, "file_changes is required"):
                    compute_share(self.mrs, group_by=group_by)
        self.assertEqual(compute_share(self.mrs, metric="M3", group_by="mr")["totals"]["mr_count"], 3)

    def test_rejects_duplicate_and_unknown_mr_file_changes(self):
        for changes, message in (
            ([*self.changes, self.changes[0]], "Duplicate file change"),
            ([*self.changes, replace(self.changes[0], removed_lines=17)], "Duplicate file change"),
            ([*self.changes, self.changes[-1]], "Duplicate file change"),
            ([*self.changes, replace(self.changes[0], project_id=105)], "unknown MR key"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    compute_share(self.mrs, file_changes=changes, group_by="extension")

    def test_validates_each_line_counter_even_outside_scope(self):
        for changes in (
            [replace(self.changes[0], added_lines=6, removed_lines=4), *self.changes[1:]],
            self.changes[:-1],
            [],
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, "File line totals .* differ from MR totals"):
                    compute_share(self.mrs, file_changes=changes, group_by="file")
        with self.assertRaisesRegex(ValueError, "File line totals .* differ from MR totals"):
            compute_share(self.mrs, file_changes=self.changes[:-1])

    def test_file_change_requires_a_path_and_nonnegative_integer_counts(self):
        with self.assertRaisesRegex(ValueError, "file_path"):
            replace(self.changes[0], file_path="")
        for invalid_count in (-1, 0.5, True):
            with self.subTest(invalid_count=invalid_count):
                with self.assertRaisesRegex(ValueError, "non-negative integer"):
                    replace(self.changes[0], added_lines=invalid_count)


if __name__ == "__main__":
    unittest.main()
