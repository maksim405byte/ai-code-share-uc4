from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from etl.classify import resolve_actor_type, set_actor_override
from etl.db import connect
from etl.dq_checks import load_dataset_json, run_dq_checks
from etl.load import load_dataset_into_db
from etl.models import DatasetPayload, normalize_timestamp

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "mini_fr4.json"


class TestETLContract110(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = self.tmp_path / "test.sqlite"
        self.raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_timestamp_normalization_to_utc(self) -> None:
        self.assertEqual(normalize_timestamp("2026-11-01T12:00:00+03:00"), "2026-11-01T09:00:00Z")
        self.assertEqual(normalize_timestamp("2026-11-01T12:00:00Z"), "2026-11-01T12:00:00Z")
        self.assertIsNone(normalize_timestamp(None))

    def test_strict_actor_attribution_no_name_heuristics(self) -> None:
        eff, src = resolve_actor_type(None)
        self.assertEqual((eff, src), ("unknown", "missing"))

        eff2, src2 = resolve_actor_type("unknown")
        self.assertEqual((eff2, src2), ("unknown", "explicit"))

        # User named "ci-bot" with actor_type="unknown" must stay unknown.
        ds = load_dataset_json(FIXTURE_PATH)
        load_dataset_into_db(ds, self.db_path, source_file=str(FIXTURE_PATH))
        conn = connect(self.db_path)
        try:
            row = conn.execute("SELECT actor_type, actor_type_source FROM users WHERE id = 4").fetchone()
            self.assertEqual(row["actor_type"], "unknown")
            self.assertEqual(row["actor_type_source"], "explicit")
        finally:
            conn.close()

    def test_load_mini_fr4_and_no_fanout_views(self) -> None:
        ds = load_dataset_json(FIXTURE_PATH)
        report, counts = load_dataset_into_db(ds, self.db_path, source_file=str(FIXTURE_PATH))
        self.assertFalse(report.has_blocking_errors)
        self.assertEqual(counts["users"], 4)
        self.assertEqual(counts["merge_requests"], 4)
        self.assertEqual(counts["discussions"], 5)
        self.assertEqual(counts["discussion_notes"], 5)
        self.assertEqual(counts["pipeline_results"], 3)

        warn_codes = {w.code for w in report.warnings}
        self.assertIn("DQ_UNKNOWN_ACTOR_PRESENT", warn_codes)
        self.assertIn("DQ_MR_MISSING_RELEASE", warn_codes)
        self.assertIn("DQ_RESOLVED_BY_MISSING_OR_EXTERNAL", warn_codes)
        self.assertIn("DQ_NOTE_AUTHOR_OUTSIDE_USERS", warn_codes)
        self.assertIn("DQ_MULTIPLE_PIPELINES_PER_MR", warn_codes)
        self.assertIn("DQ_MISSING_CHECK_STATUSES", warn_codes)

        conn = connect(self.db_path)
        try:
            # Verify NO fan-out on MR 101 (2 diffs = 140 lines, 4 discussions, 2 pipelines).
            raw_sum = conn.execute("SELECT SUM(additions + deletions) FROM diffs").fetchone()[0]
            view_sum = conn.execute("SELECT SUM(lines_changed) FROM v_mr_facts").fetchone()[0]
            self.assertEqual(raw_sum, 202)
            self.assertEqual(view_sum, raw_sum)

            mr101 = conn.execute("SELECT * FROM v_mr_facts WHERE mr_id = 101").fetchone()
            self.assertEqual(mr101["lines_changed"], 140)
            self.assertEqual(mr101["files_count"], 2)
            self.assertEqual(mr101["threads_total"], 4)
            self.assertEqual(mr101["threads_resolvable"], 3)
            self.assertEqual(mr101["threads_resolved"], 3)
            self.assertEqual(mr101["threads_unresolved"], 0)
            self.assertEqual(mr101["pipeline_runs_count"], 2)
            self.assertEqual(mr101["latest_pipeline_id"], "pipe-2")
            self.assertEqual(mr101["latest_pipeline_status"], "success")

            # Verify v_thread_facts flags for E4/E5 traceability.
            d1 = conn.execute("SELECT * FROM v_thread_facts WHERE discussion_id = 'disc-1'").fetchone()
            self.assertEqual(d1["is_self_resolved"], 1)
            self.assertEqual(d1["resolved_by_known"], 1)
            self.assertEqual(d1["has_human_comment"], 1)

            d2 = conn.execute("SELECT * FROM v_thread_facts WHERE discussion_id = 'disc-2'").fetchone()
            self.assertEqual(d2["resolved_by_id"], 999)
            self.assertEqual(d2["resolved_by_in_users"], 0)
            self.assertEqual(d2["resolved_by_known"], 0)
            self.assertEqual(d2["is_external_resolved"], 1)

            d3 = conn.execute("SELECT * FROM v_thread_facts WHERE discussion_id = 'disc-3'").fetchone()
            self.assertIsNone(d3["resolved_by_id"])
            self.assertEqual(d3["resolved_by_known"], 0)

            d4 = conn.execute("SELECT * FROM v_thread_facts WHERE discussion_id = 'disc-4'").fetchone()
            self.assertEqual(d4["resolvable"], 1)
            self.assertEqual(d4["resolved"], 0)

            # Verify v_pipeline_facts latest filtering yields 1 row per MR with CI.
            latest_rows = conn.execute(
                "SELECT mr_id, pipeline_id, status FROM v_pipeline_facts WHERE is_latest = 1 ORDER BY mr_id"
            ).fetchall()
            self.assertEqual(len(latest_rows), 2)
            self.assertEqual(latest_rows[0]["pipeline_id"], "pipe-2")
            self.assertEqual(latest_rows[1]["pipeline_id"], "pipe-3")
            self.assertEqual(
                conn.execute("SELECT lint_status, tests_status, sast_status FROM v_pipeline_facts WHERE pipeline_id = 'pipe-3'").fetchone()["lint_status"],
                "failed",
            )
            # Release label for NULL release_tag.
            mr102 = conn.execute("SELECT release_label FROM v_mr_facts WHERE mr_id = 102").fetchone()
            self.assertEqual(mr102["release_label"], "Без релиза")

            # Contract version metadata.
            meta_ver = conn.execute("SELECT value FROM schema_meta WHERE key = 'contract_version'").fetchone()[0]
            self.assertEqual(meta_ver, "1.1.0")
        finally:
            conn.close()

    def test_idempotency_and_snapshot_pruning(self) -> None:
        ds = load_dataset_json(FIXTURE_PATH)
        _, counts1 = load_dataset_into_db(ds, self.db_path)
        _, counts2 = load_dataset_into_db(ds, self.db_path)
        self.assertEqual(counts1, counts2)

        # Remove MR 104 and re-load -> pruned cleanly.
        shrunk = copy.deepcopy(self.raw)
        shrunk["merge_requests"] = [m for m in shrunk["merge_requests"] if m["id"] != 104]
        shrunk["diffs"] = [d for d in shrunk["diffs"] if d["mr_id"] != 104]
        _, counts3 = load_dataset_into_db(DatasetPayload.model_validate(shrunk), self.db_path)
        self.assertEqual(counts3["merge_requests"], 3)
        self.assertEqual(counts3["diffs"], 4)

    def test_reload_preserves_manual_actor_overrides(self) -> None:
        ds = load_dataset_json(FIXTURE_PATH)
        load_dataset_into_db(ds, self.db_path)

        conn = connect(self.db_path)
        try:
            set_actor_override(conn, user_id=4, actor_type="ai_agent", reason="Confirmed bot config", updated_by="u1")
            conn.commit()
        finally:
            conn.close()

        # Full --reload must retain manual override.
        _, counts = load_dataset_into_db(ds, self.db_path, reload_all=True)
        self.assertEqual(counts["actor_overrides"], 1)

        conn = connect(self.db_path)
        try:
            row = conn.execute("SELECT actor_type, actor_type_source FROM users WHERE id = 4").fetchone()
            self.assertEqual(row["actor_type"], "ai_agent")
            self.assertEqual(row["actor_type_source"], "manual_override")
        finally:
            conn.close()

    def test_uc4_backward_compat_without_fr4_sections(self) -> None:
        uc4_only = copy.deepcopy(self.raw)
        uc4_only.pop("discussions", None)
        uc4_only.pop("pipelines", None)
        report, counts = load_dataset_into_db(DatasetPayload.model_validate(uc4_only), self.db_path)
        self.assertFalse(report.has_blocking_errors)
        warn_codes = {w.code for w in report.warnings}
        self.assertIn("DQ_NO_DISCUSSIONS_SECTION", warn_codes)
        self.assertIn("DQ_NO_PIPELINES_SECTION", warn_codes)
        self.assertEqual(counts["discussions"], 0)
        self.assertEqual(counts["pipeline_results"], 0)
        self.assertEqual(counts["merge_requests"], 4)

    def test_blocking_dq_errors_prevent_db_write(self) -> None:
        bad = copy.deepcopy(self.raw)
        bad["users"][0]["actor_type"] = "cyborg"
        bad["diffs"][0]["additions"] = -5
        bad["merge_requests"].append(
            {"id": 999, "project_id": 9999, "author_id": 1, "state": "bogus"}
        )
        bad["pipelines"].append({"id": "pipe-bad", "mr_id": 8888, "status": "exploded"})

        report, counts = load_dataset_into_db(DatasetPayload.model_validate(bad), self.db_path)
        self.assertTrue(report.has_blocking_errors)
        self.assertEqual(counts, {})
        self.assertFalse(self.db_path.exists())

        err_codes = {e.code for e in report.errors}
        self.assertIn("DQ_INVALID_ACTOR_TYPE", err_codes)
        self.assertIn("DQ_NEGATIVE_DIFF_LINES", err_codes)
        self.assertIn("DQ_ORPHAN_MR_PROJECT", err_codes)
        self.assertIn("DQ_INVALID_MR_STATE", err_codes)
        self.assertIn("DQ_ORPHAN_PIPELINE_MR", err_codes)
        self.assertIn("DQ_INVALID_PIPELINE_STATUS", err_codes)

    def test_cli_dq_and_load_reload(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent.parent
        res_dq = subprocess.run(
            [sys.executable, "-m", "etl.dq_checks", "--input", str(FIXTURE_PATH)],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_dq.returncode, 0, res_dq.stderr)
        self.assertIn("0 error(s)", res_dq.stdout)

        res_load = subprocess.run(
            [
                sys.executable,
                "-m",
                "etl.load",
                "--input",
                str(FIXTURE_PATH),
                "--db",
                str(self.db_path),
                "--reload",
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_load.returncode, 0, res_load.stderr)
        self.assertIn("contract v1.1.0", res_load.stdout)


if __name__ == "__main__":
    unittest.main()
