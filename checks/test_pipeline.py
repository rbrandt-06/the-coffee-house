"""
Tests for scripts/pipeline.py (the engine behind /run-pipeline).

    .venv\\Scripts\\python.exe -m unittest checks.test_pipeline -v

Every test runs on an ISOLATED copy of the project data (data/raw, data/cleaned,
output/, checks/raw_manifest.json) in a temporary folder. The real data, ledger
and database are never touched, and neither real batch is approved.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks.validate import read_csv_untrusted, sha256_file  # noqa: E402
from scripts import pipeline as PL  # noqa: E402


def make_sandbox(dest: Path) -> Path:
    """Isolated project at the 16 Nov snapshot state (independent of official runs already promoted)."""
    from checks.sandbox_utils import snapshot_project
    return snapshot_project(dest)


class PipelineTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.real_before = PL.live_fingerprint(PL.Paths(ROOT))

    @classmethod
    def tearDownClass(cls):
        assert PL.live_fingerprint(PL.Paths(ROOT)) == cls.real_before, "REAL project data changed!"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="coffee_pipeline_"))
        self.root = make_sandbox(self.tmp / "project")
        self.p = PL.Paths(self.root)
        self.report = self.tmp / "review.md"
        self.report.write_text("## Reviewer verdict: PASS\n(test report)\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ledger(self) -> list[str]:
        f = self.p.clean / "approved_batches.csv"
        return list(read_csv_untrusted(f)["batch_file"]) if f.exists() else []

    # --- staging --------------------------------------------------------------------
    def test_stage_is_isolated_and_complete(self):
        before = PL.live_fingerprint(self.p)
        run = PL.stage("new_sales_01.csv", self.root)
        self.assertEqual(run.state["status"], "STAGED")
        self.assertEqual(PL.live_fingerprint(self.p), before)               # live untouched
        self.assertTrue(Path(run.state["candidate_db"]).exists())
        self.assertEqual(run.state["figures"]["as_of_date"], "2026-11-23")
        self.assertEqual(self.ledger(), [])
        log = run.log_file.read_text(encoding="utf-8")
        for part in ("1. Validation", "2. Duplicates and sequencing", "Self-checks", "Proposed results", "Anomalies"):
            self.assertIn(part, log)
        self.assertIn("EMBEDDED_INSTRUCTION", log)                          # broken_sales anomaly recorded
        self.assertIn("orders", PL.summary(run.id, self.root))

    def test_broken_batch_fails_validation_and_changes_nothing(self):
        before = PL.live_fingerprint(self.p)
        with self.assertRaises(PL.PipelineError):
            PL.stage("broken_sales.csv", self.root)
        self.assertEqual(PL.live_fingerprint(self.p), before)
        log = next(self.p.runs.glob("*broken_sales_run.md")).read_text(encoding="utf-8")
        self.assertIn("FAILED at validation", log)

    def test_out_of_order_batch_fails_sequencing(self):
        with self.assertRaises(PL.PipelineError) as ctx:
            PL.stage("new_sales_02.csv", self.root)
        self.assertIn("sequencing", str(ctx.exception))

    def test_tampered_raw_data_stops_the_run(self):
        f = self.p.raw / "sales_history.csv"
        f.write_bytes(f.read_bytes() + b"TXN-20261115-9999,2026-11-15,M01,1,\n")
        with self.assertRaises(PL.PipelineError) as ctx:
            PL.stage("new_sales_01.csv", self.root)
        self.assertIn("validation", str(ctx.exception))

    def test_second_pending_run_for_same_batch_refused(self):
        PL.stage("new_sales_01.csv", self.root)
        with self.assertRaises(PL.PipelineError) as ctx:
            PL.stage("new_sales_01.csv", self.root)
        self.assertIn("pending run", str(ctx.exception))

    # --- review and approval gates --------------------------------------------------------
    def test_promotion_requires_reviewer_pass_and_approval(self):
        run = PL.stage("new_sales_01.csv", self.root)
        with self.assertRaises(PL.PipelineError):
            PL.promote(run.id, "user", "approve", self.root)                # no review yet
        fail_report = self.tmp / "fail.md"
        fail_report.write_text("## Reviewer verdict: FAIL\n", encoding="utf-8")
        PL.record_review(run.id, "FAIL", fail_report, self.root)
        with self.assertRaises(PL.PipelineError):
            PL.promote(run.id, "user", "approve", self.root)                # reviewer failed
        self.assertEqual(self.ledger(), [])

    def test_empty_approval_refused(self):
        run = PL.stage("new_sales_01.csv", self.root)
        PL.record_review(run.id, "PASS", self.report, self.root)
        with self.assertRaises(PL.PipelineError):
            PL.promote(run.id, "user", "  ", self.root)

    # --- promotion ---------------------------------------------------------------------------
    def test_full_promotion_then_duplicate_refused(self):
        run = PL.stage("new_sales_01.csv", self.root)
        PL.record_review(run.id, "PASS", self.report, self.root)
        run = PL.promote(run.id, "test user", "approve run (TEST, isolated sandbox)", self.root)
        self.assertEqual(run.state["status"], "PROMOTED")
        self.assertEqual(self.ledger(), ["new_sales_01.csv"])
        self.assertTrue(any("dashboard verified" in s for s in run.state["log"]["9. Promotion"]))
        self.assertTrue((self.p.runs / f"{run.id}_reviewer_report.md").exists())
        log = run.log_file.read_text(encoding="utf-8")
        for part in ("5. Reviewer verdict", "8. Human approval", "9. Promotion", "PROMOTED"):
            self.assertIn(part, log)
        with self.assertRaises(PL.PipelineError) as ctx:                   # duplicate processing
            PL.stage("new_sales_01.csv", self.root)
        self.assertIn("already", str(ctx.exception))
        run2 = PL.stage("new_sales_02.csv", self.root)                     # next batch in sequence works
        self.assertEqual(run2.state["figures"]["as_of_date"], "2026-11-30")

    def test_ledger_records_human_approval_time_not_staging_time(self):
        import sqlite3
        import time
        run = PL.stage("new_sales_01.csv", self.root)
        staged_at = read_csv_untrusted(Path(run.state["staged_clean"]) / "approved_batches.csv")["approved_at"].iloc[0]
        PL.record_review(run.id, "PASS", self.report, self.root)
        time.sleep(1.2)                                                        # approval strictly after staging
        run = PL.promote(run.id, "user", "approve", self.root)
        approved = next(h["time"] for h in run.state["history"] if h["status"] == "APPROVED")
        live = read_csv_untrusted(self.p.clean / "approved_batches.csv")["approved_at"].iloc[0]
        self.assertEqual(live, approved)
        self.assertNotEqual(live, staged_at)
        with sqlite3.connect(self.p.db) as c:                                  # database agrees with the ledger
            self.assertEqual(c.execute("SELECT approved_at FROM approved_batches").fetchone()[0], approved)

    def test_correct_approval_time_for_run_promoted_before_the_fix(self):
        run = PL.stage("new_sales_01.csv", self.root)
        PL.record_review(run.id, "PASS", self.report, self.root)
        run = PL.promote(run.id, "user", "approve", self.root)
        approved = next(h["time"] for h in run.state["history"] if h["status"] == "APPROVED")
        PL.set_ledger_approved_at(self.p.clean, "new_sales_01.csv", "2000-01-01T00:00:00")   # simulate old behaviour
        PL.load_database(self.p.clean, self.p.out, self.p.url())
        result = PL.correct_approval_time(run.id, self.root)
        self.assertEqual(result, f"2000-01-01T00:00:00 -> {approved}")
        self.assertEqual(read_csv_untrusted(self.p.clean / "approved_batches.csv")["approved_at"].iloc[0], approved)
        evidence = self.p.runs / f"{run.id}_ledger_before_correction.csv"
        self.assertEqual(read_csv_untrusted(evidence)["approved_at"].iloc[0], "2000-01-01T00:00:00")   # preserved
        self.assertIn("Corrections", run.log_file.read_text(encoding="utf-8"))

    def test_failure_during_promotion_rolls_back(self):
        for point in ("before_db", "after_db"):
            with self.subTest(point=point):
                run = PL.stage("new_sales_01.csv", self.root)
                PL.record_review(run.id, "PASS", self.report, self.root)
                before = PL.live_fingerprint(self.p)
                with self.assertRaises(PL.PipelineError):
                    PL.promote(run.id, "user", "approve", self.root, _inject_failure=point)
                self.assertEqual(PL.live_fingerprint(self.p), before)      # last good state preserved
                self.assertEqual(self.ledger(), [])
                self.assertEqual(PL.Run(self.p, run.id).state["status"], "FAILED_ROLLED_BACK")

    def test_promotion_refused_if_live_changed_since_staging(self):
        run = PL.stage("new_sales_01.csv", self.root)
        PL.record_review(run.id, "PASS", self.report, self.root)
        (self.p.out / "analysis_summary.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(PL.PipelineError) as ctx:
            PL.promote(run.id, "user", "approve", self.root)
        self.assertIn("changed since", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
