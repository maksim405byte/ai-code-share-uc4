import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from core.metrics import compute_share
from core.models import NormalizedFileChange, NormalizedMR, NormalizedRelease
from core.reports import build_release_report, build_trend
from core.scopes import ScopeParams


START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = START + timedelta(days=1)


class MergePeriodTests(unittest.TestCase):
    def test_half_open_interval_checks_instants_and_preserves_no_period_behavior(self):
        offset = timezone(timedelta(hours=3))
        instants = (
            START - timedelta(microseconds=1), START.astimezone(offset),
            END - timedelta(microseconds=1), END.astimezone(offset), None,
        )
        mrs = [NormalizedMR(1, iid, "merged", 0, 0, merged_at=date) for iid, date in enumerate(instants)]
        mrs.append(NormalizedMR(1, 5, "opened", 0, 0))
        scope = ScopeParams(coverage="all", merged_from=START.astimezone(offset), merged_to=END)
        report = compute_share(mrs, metric="M3", group_by="mr", scope=scope)
        self.assertEqual([group["key"]["iid"] for group in report["groups"]], [1, 2])
        self.assertEqual(report["meta"]["scope"]["merged_from"], START.isoformat())
        self.assertEqual(report["meta"]["scope"]["merged_to"], END.isoformat())
        unfiltered = compute_share(mrs, scope=ScopeParams(coverage="all"))
        self.assertEqual(unfiltered["totals"]["mr_count"], 6)
        self.assertNotIn("merged_from", unfiltered["meta"]["scope"])
        self.assertNotIn("merged_to", unfiltered["meta"]["scope"])

    def test_one_sided_and_empty_periods_combine_with_other_filters(self):
        mrs = [
            NormalizedMR(1, 1, "merged", 1, 0, merged_at=START),
            NormalizedMR(1, 2, "merged", 2, 0, merged_at=END),
            NormalizedMR(2, 1, "merged", 4, 0, merged_at=END),
        ]
        for scope, lines in (
            (ScopeParams(project_ids=(1,), merged_from=END), 2),
            (ScopeParams(merged_to=END), 1),
            (ScopeParams(merged_from=END, merged_to=END), 0),
        ):
            with self.subTest(scope=scope):
                self.assertEqual(compute_share(mrs, scope=scope)["totals"]["churn_lines"], lines)

    def test_rejects_naive_datetimes_and_reversed_periods(self):
        naive = START.replace(tzinfo=None)
        with self.assertRaisesRegex(ValueError, "merged_at.*timezone-aware"):
            NormalizedMR(1, 1, "merged", 0, 0, merged_at=naive)
        with self.assertRaisesRegex(ValueError, "merged_from.*timezone-aware"):
            ScopeParams(merged_from=naive)
        with self.assertRaisesRegex(ValueError, "merged_to.*timezone-aware"):
            ScopeParams(merged_to=naive)
        with self.assertRaisesRegex(ValueError, "at or before"):
            ScopeParams(merged_from=END, merged_to=START)


class ReleaseReportTests(unittest.TestCase):
    def setUp(self):
        self.mrs = [
            NormalizedMR(
                1, 1, "merged", 6, 4, "ai_agent", "alpha", "apps", 11, "Backend",
                merged_at=START, title="Update API", author_name="Agent",
            ),
            NormalizedMR(
                1, 2, "merged", 4, 0, "human", "alpha", "apps", 22, "Reviewer",
                merged_at=END, title="Review API", author_name="User",
            ),
            NormalizedMR(
                2, 1, "merged", 1, 5, None, "alpha", "services", 11, None,
                merged_at=START, title="Update library", author_name="New name",
            ),
            NormalizedMR(2, 2, "merged", 2, 0, merged_at=START),
            NormalizedMR(2, 3, "opened", 10, 0, "ai_agent", "alpha"),
        ]
        self.changes = [
            NormalizedFileChange(1, 1, "src/app.py", 4, 2),
            NormalizedFileChange(1, 1, "README", 2, 2),
            NormalizedFileChange(1, 2, "src/app.py", 4, 0),
            NormalizedFileChange(2, 1, "src/app.py", 1, 5),
            NormalizedFileChange(2, 2, "README", 2, 0),
            NormalizedFileChange(2, 3, "src/app.py", 10, 0),
        ]

    def test_release_detail_totals_breakdowns_top_files_and_mr_details(self):
        report = build_release_report(iter(reversed(self.mrs)), release_tag="alpha", file_changes=iter(self.changes))
        self.assertEqual(report["meta"]["metric"], "M1")
        self.assertEqual(report["totals"]["churn_lines"], 20)
        self.assertEqual(report["totals"]["mr_count"], 3)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        for name, groups in report["breakdowns"].items():
            with self.subTest(name=name):
                self.assertEqual(sum(group["churn_lines"] for group in groups), 20)
        authors = {group["key"]: group for group in report["breakdowns"]["authors"]}
        self.assertEqual(authors[11]["actor_types"], ["ai_agent", "unknown"])
        self.assertEqual(authors[11]["names"], ["Agent", "New name"])
        self.assertEqual(authors[11]["roles"], ["Backend", None])
        self.assertEqual(authors[11]["churn_lines"], 16)
        self.assertEqual(report["top_files"][0], {
            "key": {"project_id": 1, "file_path": "src/app.py"}, "ai_share": 60.0, "churn_lines": 10,
        })
        self.assertEqual([row["key"]["project_id"] for row in report["top_files"]], [1, 2, 1])
        mr, _, _ = report["merge_requests"]
        self.assertEqual(mr["key"], {"project_id": 1, "iid": 1})
        self.assertEqual(mr["title"], "Update API")
        self.assertEqual(mr["author"], {"id": 11, "name": "Agent", "actor_type": "ai_agent", "role": "Backend"})
        self.assertEqual(mr["churn_lines"], sum(file["churn_lines"] for file in mr["files"]))
        self.assertEqual([file["file_path"] for file in mr["files"]], ["README", "src/app.py"])

    def test_unreleased_empty_and_release_scope_intersection(self):
        report = build_release_report(
            self.mrs, release_tag="unreleased", file_changes=self.changes, scope=ScopeParams(coverage="all")
        )
        self.assertEqual(report["totals"]["churn_lines"], 2)
        self.assertEqual(report["merge_requests"][0]["author"]["actor_type"], "unknown")
        for release_tag, scope in (("absent", ScopeParams()), ("alpha", ScopeParams(release_tags=("other",)))):
            with self.subTest(release_tag=release_tag, scope=scope):
                empty = build_release_report(self.mrs, release_tag=release_tag, file_changes=self.changes, scope=scope)
                self.assertEqual(empty["merge_requests"], [])
                self.assertEqual(empty["top_files"], [])
                self.assertIsNone(empty["totals"]["categories"]["ai_agent"]["share"])

    def test_release_period_top_limit_and_deterministic_ties(self):
        report = build_release_report(
            self.mrs, release_tag="alpha", file_changes=self.changes, top_n=2,
            scope=ScopeParams(merged_from=START, merged_to=END),
        )
        self.assertEqual(report["totals"]["churn_lines"], 16)
        self.assertEqual([file["key"]["project_id"] for file in report["top_files"]], [1, 2])
        report = build_release_report(self.mrs, release_tag="alpha", file_changes=self.changes, top_n=0)
        self.assertEqual(report["top_files"], [])
        self.assertEqual(report["totals"]["churn_lines"], 20)
        with self.assertRaisesRegex(ValueError, "top_n"):
            build_release_report(self.mrs, release_tag="alpha", file_changes=self.changes, top_n=-1)

    def test_release_details_reuse_file_integrity_checks_even_outside_release(self):
        with self.assertRaisesRegex(ValueError, "File line totals"):
            build_release_report(self.mrs, release_tag="alpha", file_changes=self.changes[:-1])


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.releases = [
            NormalizedRelease("second", START + timedelta(days=2)),
            NormalizedRelease("alpha", START),
            NormalizedRelease("z-empty", START + timedelta(days=1)),
            NormalizedRelease("third", START + timedelta(days=3)),
        ]
        self.mrs = [
            NormalizedMR(1, 1, "merged", 4, 0, "ai_agent", "alpha", merged_at=START),
            NormalizedMR(1, 2, "merged", 1, 0, "human", "alpha", merged_at=START),
            NormalizedMR(1, 3, "merged", 5, 0, "human", "second", merged_at=END),
            NormalizedMR(1, 4, "merged", 5, 0, "ai_agent", "second", merged_at=END),
            NormalizedMR(1, 5, "merged", 6, 4, "human", "third", merged_at=END),
            NormalizedMR(1, 6, "merged", 6, 4, "unknown", "third", merged_at=END),
            NormalizedMR(1, 7, "merged", 1, 0, "ai_agent", merged_at=START),
            NormalizedMR(1, 8, "opened", 90, 0, "ai_agent", "alpha"),
        ]

    def test_trend_orders_by_date_keeps_empty_releases_and_computes_deltas(self):
        report = build_trend(iter(self.mrs), iter(self.releases), scope=ScopeParams(coverage="all"))
        self.assertEqual(report["meta"]["scope"]["coverage"], "merged")
        points = report["points"]
        self.assertEqual([point["release_tag"] for point in points], ["alpha", "z-empty", "second", "third", "unreleased"])
        self.assertEqual([point["churn_lines"] for point in points], [5, 0, 10, 20, 1])
        self.assertEqual([point["shares"]["ai_agent"] for point in points], [80, None, 50, 0, 100])
        self.assertEqual([point["ai_delta_pp"] for point in points], [None, None, None, -50, 100])
        self.assertEqual(points[3]["shares"], {"ai_agent": 0.0, "human": 50.0, "unknown": 50.0})
        self.assertIsNone(points[-1]["released_at"])
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_trend_uses_merged_coverage_and_preserves_filters(self):
        mrs = [
            *self.mrs,
            NormalizedMR(1, 9, "closed", 90, 0, "ai_agent"),
            NormalizedMR(2, 1, "merged", 90, 0, "human", "alpha", merged_at=START),
        ]
        scope = ScopeParams(
            coverage="all", release_tags=("alpha", "unreleased"), project_ids=(1,), merged_to=END
        )
        report = build_trend(mrs, self.releases, scope=scope)
        self.assertEqual(report, build_trend(mrs, self.releases, scope=replace(scope, coverage="merged")))
        effective = report["meta"]["scope"]
        self.assertEqual(effective["coverage"], "merged")
        self.assertEqual(effective["project_ids"], [1])
        self.assertEqual(effective["release_tags"], ["alpha", "unreleased"])
        self.assertEqual(effective["merged_to"], END.isoformat())
        self.assertEqual(
            [(point["release_tag"], point["churn_lines"]) for point in report["points"]],
            [("alpha", 5), ("unreleased", 1)],
        )
        unreleased = build_trend(mrs, self.releases, scope=ScopeParams(coverage="all"))["points"][-1]
        self.assertEqual((unreleased["mr_count"], unreleased["churn_lines"]), (1, 1))

    def test_trend_period_retains_catalog_dates_and_ties_sort_by_tag(self):
        releases = [*self.releases, NormalizedRelease("a-empty", END.astimezone(timezone(timedelta(hours=3))))]
        points = build_trend(self.mrs, releases, scope=ScopeParams(merged_to=END))["points"]
        self.assertEqual([point["release_tag"] for point in points], ["alpha", "a-empty", "z-empty", "second", "third", "unreleased"])
        self.assertEqual(points[1]["released_at"], points[2]["released_at"])
        self.assertEqual(points[3]["churn_lines"], 0)
        self.assertIsNone(points[-1]["ai_delta_pp"])

    def test_empty_trend_and_tag_filter(self):
        empty, = build_trend([], [])["points"]
        self.assertEqual(empty["release_tag"], "unreleased")
        self.assertTrue(all(share is None for share in empty["shares"].values()))
        scope = ScopeParams(release_tags=("alpha", "second"))
        points = build_trend(self.mrs, self.releases, scope=scope)["points"]
        self.assertEqual([point["release_tag"] for point in points], ["alpha", "second", "unreleased"])
        self.assertEqual(points[1]["ai_delta_pp"], -30)
        self.assertIsNone(points[-1]["ai_delta_pp"])

    def test_zero_churn_mr_counts_but_has_no_share(self):
        zero_mr = replace(self.mrs[0], added_lines=0)
        point = build_trend([zero_mr], self.releases)["points"][0]
        self.assertEqual(point["mr_count"], 1)
        self.assertEqual(point["churn_lines"], 0)
        self.assertIsNone(point["shares"]["ai_agent"])

    def test_invalid_catalog_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate release tag"):
            build_trend([], [self.releases[0], self.releases[0]])
        with self.assertRaisesRegex(ValueError, "missing from the catalog: alpha"):
            build_trend([self.mrs[0]], [])
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            NormalizedRelease("new", START.replace(tzinfo=None))
        with self.assertRaisesRegex(ValueError, "non-reserved"):
            NormalizedRelease("unreleased", START)


if __name__ == "__main__":
    unittest.main()
