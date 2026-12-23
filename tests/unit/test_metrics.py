import json
import unittest
from dataclasses import replace

from core.metrics import compute_share
from core.models import NormalizedMR
from core.scopes import ScopeParams


class ComputeShareTests(unittest.TestCase):
    def setUp(self):
        self.ai = NormalizedMR(
            project_id=101, iid=7, state="merged", added_lines=10, removed_lines=3,
            actor_type="ai_agent", release_tag="v1.3.0", group_path="team/a",
            author_id=1, role="Backend",
        )
        self.human = NormalizedMR(
            project_id=104, iid=7, state="merged", added_lines=2, removed_lines=8,
            actor_type="human", release_tag="v1.3.0", group_path="team/a",
            author_id=2, role="Reviewer",
        )
        self.unknown = NormalizedMR(
            project_id=101, iid=8, state="merged", added_lines=3, removed_lines=1,
            actor_type="bot", group_path="team/b", author_id=3,
        )
        self.opened = NormalizedMR(
            project_id=101, iid=9, state="opened", added_lines=6, removed_lines=1,
            group_path="team/b",
        )
        self.records = [self.ai, self.human, self.unknown, self.opened]

    def test_formulas_and_full_precision_on_default_merged_scope(self):
        for metric, measure, expected in (
            ("M1", "churn", (13, 10, 4)),
            ("M2", "added", (10, 2, 3)),
            ("M3", "mr_count", (1, 1, 1)),
        ):
            with self.subTest(metric=metric):
                report = compute_share(iter(self.records), metric=metric)
                self.assertEqual(report["meta"]["measure"], measure)
                self.assertEqual(report["meta"]["metric_version"], "1.0.0")
                self.assertEqual(report["meta"]["report_schema_version"], "0.1.0")
                self.assertNotIn("contract_version", report["meta"])
                self.assertEqual(report["meta"]["scope"]["coverage"], "merged")
                self.assertEqual(report["trace"], {"input_mr_count": 4, "selected_mr_count": 3})
                totals = report["totals"]
                self.assertEqual(totals["measure_value"], sum(expected))
                self.assertEqual(totals["mr_count"], 3)
                self.assertEqual(totals["churn_lines"], 27)
                self.assertEqual(totals["added_lines"], 15)
                self.assertEqual(totals["removed_lines"], 12)
                for category, value in zip(("ai_agent", "human", "unknown"), expected):
                    entry = totals["categories"][category]
                    self.assertEqual(entry["measure_value"], value)
                    self.assertEqual(entry["mr_count"], 1)
                    self.assertEqual(entry["share"], 100 * value / sum(expected))

    def test_empty_input_for_each_metric(self):
        for metric in ("M1", "M2", "M3"):
            with self.subTest(metric=metric):
                report = compute_share([], metric=metric, group_by="release")
                self.assertEqual(report["groups"], [])
                self.assertEqual(report["totals"]["measure_value"], 0)
                self.assertEqual(report["trace"], {"input_mr_count": 0, "selected_mr_count": 0})
                for category in report["totals"]["categories"].values():
                    self.assertEqual(category["mr_count"], 0)
                    self.assertEqual(category["measure_value"], 0)
                    self.assertIsNone(category["share"])

    def test_zero_added_lines_still_counts_the_mr(self):
        mr = replace(self.ai, added_lines=0)
        report = compute_share([mr], metric="M2", group_by="release")
        for breakdown in (report["totals"], report["groups"][0]):
            self.assertEqual(breakdown["measure_value"], 0)
            self.assertEqual(breakdown["removed_lines"], 3)
            self.assertEqual(breakdown["mr_count"], 1)
            self.assertEqual(breakdown["categories"]["ai_agent"]["mr_count"], 1)
            for category in breakdown["categories"].values():
                self.assertIsNone(category["share"])
        self.assertIsNone(report["groups"][0]["share_of_slice"])

    def test_zero_churn_group_in_a_nonzero_slice(self):
        mr = replace(self.unknown, added_lines=0, removed_lines=0)
        report = compute_share([self.ai, mr], group_by="release")
        groups = {group["key"]: group for group in report["groups"]}
        self.assertEqual(groups["unreleased"]["share_of_slice"], 0.0)
        self.assertIsNone(groups["unreleased"]["categories"]["unknown"]["share"])
        self.assertEqual(report["totals"]["categories"]["unknown"]["share"], 0.0)
        self.assertEqual(report["totals"]["categories"]["unknown"]["mr_count"], 1)

    def test_attribution_uses_exact_actor_type(self):
        cases = (None, "", "AI_AGENT", "ai_agent ", "bot", "unknown")
        for actor_type in cases:
            with self.subTest(actor_type=actor_type):
                mr = replace(self.ai, actor_type=actor_type, role="AI agent")
                categories = compute_share([mr])["totals"]["categories"]
                self.assertEqual(categories["unknown"]["share"], 100.0)
                self.assertEqual(categories["ai_agent"]["share"], 0.0)
                self.assertEqual(categories["human"]["share"], 0.0)

    def test_all_coverage_and_release_filter_across_projects(self):
        tagged_open = replace(self.opened, iid=10, release_tag="v1.3.0")
        closed = replace(self.opened, iid=11, state="closed")
        records = [*self.records, tagged_open, closed]
        scope = ScopeParams(coverage="all")
        report = compute_share(records, scope=scope, group_by="release")
        self.assertEqual(report["totals"]["mr_count"], 6)
        groups = {group["key"]: group for group in report["groups"]}
        release, unreleased, unassigned = groups["v1.3.0"], groups["unreleased"], groups[None]
        self.assertEqual((release["key"], release["mr_count"]), ("v1.3.0", 2))
        self.assertEqual(release["categories"]["ai_agent"]["share"], 100 * 13 / 23)
        self.assertEqual(release["share_of_slice"], 100 * 23 / 48)
        self.assertEqual((unreleased["key"], unreleased["mr_count"]), ("unreleased", 1))
        self.assertEqual((unassigned["key"], unassigned["mr_count"]), (None, 3))
        for key, count in (("v1.3.0", 2), ("unreleased", 1), (None, 3)):
            with self.subTest(key=key):
                narrowed = replace(scope, release_tags=(key,))
                filtered = compute_share(records, scope=narrowed)
                self.assertEqual(filtered["totals"]["mr_count"], count)

    def test_filters_combine_and_empty_filter_selects_nothing(self):
        scope = ScopeParams(
            release_tags=("v1.3.0", "unreleased"),
            project_ids=(101, 104),
            group_paths=("team/a",),
            author_ids=(1, 3),
            roles=("Backend",),
            mr_keys=((101, 7), (101, 8), (104, 7)),
        )
        report = compute_share(self.records, scope=scope)
        self.assertEqual(report["totals"]["mr_count"], 1)
        self.assertEqual(report["totals"]["measure_value"], 13)
        self.assertEqual(
            report["meta"]["scope"]["mr_keys"],
            [{"project_id": 101, "iid": 7}, {"project_id": 101, "iid": 8}, {"project_id": 104, "iid": 7}],
        )
        for name, value in (
            ("release_tags", ("v1.6.0",)),
            ("project_ids", (103,)),
            ("group_paths", ("unused",)),
            ("author_ids", (42,)),
            ("roles", ("QA",)),
            ("mr_keys", ((104, 7),)),
            ("project_ids", ()),
        ):
            with self.subTest(name=name, value=value):
                narrowed = replace(scope, **{name: value})
                filtered = compute_share(self.records, scope=narrowed)
                self.assertEqual(filtered["totals"]["mr_count"], 0)

    def test_all_group_dimensions_and_json_roundtrip(self):
        for group_by, keys in (
            ("release", ["unreleased", "v1.3.0"]),
            ("project", [101, 104]),
            ("project_group", ["team/a", "team/b"]),
            ("author", [1, 2, 3]),
            ("role", ["Backend", "Reviewer", None]),
            ("mr", [
                {"project_id": 101, "iid": 7},
                {"project_id": 101, "iid": 8},
                {"project_id": 104, "iid": 7},
            ]),
        ):
            with self.subTest(group_by=group_by):
                report = compute_share(reversed(self.records), group_by=group_by)
                self.assertEqual([group["key"] for group in report["groups"]], keys)
                self.assertEqual(sum(group["mr_count"] for group in report["groups"]), 3)
                self.assertEqual(sum(group["measure_value"] for group in report["groups"]), 27)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_duplicate_composite_keys_raise_even_outside_scope(self):
        for records in (
            [self.ai, self.ai],
            [self.ai, replace(self.ai, added_lines=999)],
            [self.opened, self.opened],
        ):
            with self.subTest(records=records):
                with self.assertRaisesRegex(ValueError, "Duplicate MR key"):
                    compute_share(records)
        self.assertEqual(compute_share([self.ai, self.human], metric="M3")["totals"]["mr_count"], 2)

    def test_invalid_options_and_normalized_counts(self):
        with self.assertRaisesRegex(ValueError, "Unknown metric"):
            compute_share([], metric="M4")
        with self.assertRaisesRegex(ValueError, "Unknown grouping"):
            compute_share([], group_by="unsupported")
        with self.assertRaisesRegex(ValueError, "Unknown coverage"):
            ScopeParams(coverage="opened")
        for bad_count in (-1, True, 1.5):
            with self.subTest(bad_count=bad_count):
                with self.assertRaisesRegex(ValueError, "non-negative integer"):
                    replace(self.ai, removed_lines=bad_count)
        for bad_tag in ("", "unreleased"):
            with self.subTest(bad_tag=bad_tag):
                with self.assertRaisesRegex(ValueError, "non-empty, non-reserved tag"):
                    replace(self.ai, release_tag=bad_tag)

    def test_normalized_mr_accepts_only_contract_states(self):
        for state in ("opened", "closed", "merged"):
            with self.subTest(state=state):
                self.assertEqual(replace(self.ai, state=state).state, state)
        for state in ("", "open", "MERGED", " merged ", None):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, "Unknown MR state"):
                replace(self.ai, state=state)


if __name__ == "__main__":
    unittest.main()
