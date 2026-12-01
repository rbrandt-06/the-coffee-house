"""
Tests for the gated cloud publication step (scripts/cloud_publish.py, `pipeline.py publish-cloud`).

    .venv\\Scripts\\python.exe -m unittest checks.test_cloud_publish -v

Everything runs in an ISOLATED sandbox project, and the "cloud" is a temporary SQLite file standing in for
MySQL (CloudTarget). The live cloud database is never contacted: a guard below makes any attempt to build the
real MySQL target fail the test. The real project data is fingerprinted before and after.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import cloud_publish as CP  # noqa: E402
from scripts import pipeline as PL  # noqa: E402
from scripts.path_redaction import contains_personal_paths  # noqa: E402

APPROVAL = "publish {rid}"


class CloudPublishTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.real_before = PL.live_fingerprint(PL.Paths(ROOT))
        cls.guard = mock.patch.object(CP, "assigned_mysql_target",
                                      side_effect=AssertionError("tests must never touch the live cloud database"))
        cls.guard.start()
        cls.base = Path(tempfile.mkdtemp(prefix="coffee_publish_base_"))
        from checks.sandbox_utils import snapshot_project
        root = snapshot_project(cls.base / "project")
        report = cls.base / "review.md"
        report.write_text("## Reviewer verdict: PASS\n(test report)\n", encoding="utf-8")
        cls.report = report
        run = PL.stage("new_sales_01.csv", root)
        PL.record_review(run.id, "PASS", report, root)
        PL.promote(run.id, "test user", f"approve {run.id} (TEST sandbox)", root)
        cls.run1 = run.id

    @classmethod
    def tearDownClass(cls):
        cls.guard.stop()
        shutil.rmtree(cls.base, ignore_errors=True)
        assert PL.live_fingerprint(PL.Paths(ROOT)) == cls.real_before, "REAL project data changed!"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="coffee_publish_"))
        self.root = self.tmp / "project"
        shutil.copytree(self.base / "project", self.root)
        self.p = PL.Paths(self.root)
        self.cloud_db = self.tmp / "fake_cloud.db"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers ---------------------------------------------------------------------------
    def target(self):
        return CP.sqlite_target(self.cloud_db)

    def publish(self, rid, approval=None, **kw):
        return CP.publish(rid, "test user", APPROVAL.format(rid=rid) if approval is None else approval,
                          self.root, target=self.target(), **kw)

    def cloud_digests(self):
        t = self.target()
        try:
            return CP._digests(t.engine) if self.cloud_db.exists() else None
        finally:
            t.engine.dispose()

    def status(self, rid):
        return PL.Run(self.p, rid).state["status"]

    def log(self, rid):
        return (self.p.runs / f"{rid}_run.md").read_text(encoding="utf-8")

    def promote_run2(self):
        run = PL.stage("new_sales_02.csv", self.root)
        PL.record_review(run.id, "PASS", self.report, self.root)
        PL.promote(run.id, "test user", f"approve {run.id}", self.root)
        return run.id

    # tests -------------------------------------------------------------------------------
    def test_first_publish_backs_up_copies_verifies_and_logs(self):
        r = self.publish(self.run1)
        self.assertEqual(r["outcome"], "PUBLISHED and verified")
        self.assertEqual(r["guard"]["verdict"], "empty")
        v = r["verification"]
        self.assertTrue(v["ok"])
        self.assertEqual((v["tables_identical"], v["cell_mismatches"]), (14, 0))
        self.assertEqual(v["cloud_ledger"], ["new_sales_01.csv"])
        self.assertEqual(self.status(self.run1), "PUBLISHED_CLOUD")
        log = self.log(self.run1)
        self.assertIn("## 11. Cloud publication", log)
        self.assertIn("**Outcome: PUBLISHED and verified**", log)
        self.assertIn("PUBLISHED TO CLOUD", log)
        self.assertTrue((self.root / r["backup"]["file"]).exists())
        ev = json.loads(Path(r["evidence"]).read_text(encoding="utf-8"))
        self.assertEqual(ev["outcome"], "PUBLISHED and verified")
        # publishing again: nothing to do, cloud untouched
        before = self.cloud_digests()
        again = self.publish(self.run1)
        self.assertTrue(again["outcome"].startswith("NOTHING TO PUBLISH"))
        self.assertEqual(self.cloud_digests(), before)

    def test_newer_run_publishes_over_older_cloud_state_with_backup(self):
        self.publish(self.run1)
        older = self.cloud_digests()
        rid2 = self.promote_run2()
        r = self.publish(rid2)
        self.assertEqual(r["outcome"], "PUBLISHED and verified")
        self.assertEqual(r["guard"]["verdict"], "behind")
        self.assertTrue(r["backup"]["matches_cloud"])
        self.assertEqual(r["backup"]["table_sha256"], older)           # backup = the cloud before publishing
        self.assertEqual(r["verification"]["cloud_ledger"], ["new_sales_01.csv", "new_sales_02.csv"])

    def test_older_run_cannot_overwrite_newer_cloud_data(self):
        self.publish(self.run1)
        with self.target().engine.begin() as c:                       # someone published a newer batch
            c.execute(text("INSERT INTO approved_batches (batch_file, sha256, rows, first_date, last_date, approved_at) "
                           "VALUES ('new_sales_02.csv', 'x', 1, '2026-11-23', '2026-11-29', '2026-12-01T09:00:00')"))
        before = self.cloud_digests()
        r = self.publish(self.run1)
        self.assertIn("REFUSED by the stale-overwrite guard (ahead)", r["outcome"])
        self.assertEqual(self.cloud_digests(), before)
        self.assertEqual(self.status(self.run1), "PUBLISH_REFUSED")
        self.assertIn("NEWER data", self.log(self.run1))

    def test_superseded_run_refused_because_local_state_is_a_later_run(self):
        rid2 = self.promote_run2()
        r = self.publish(self.run1)                                    # run 1 is no longer the live state
        self.assertTrue(r["outcome"].startswith("REFUSED at G2"))
        self.assertFalse(self.cloud_db.exists() and self.cloud_digests())
        self.assertEqual(self.publish(rid2)["outcome"], "PUBLISHED and verified")

    def test_same_batches_different_content_refused(self):
        self.publish(self.run1)
        with self.target().engine.begin() as c:
            c.execute(text("UPDATE order_recommendations SET order_cost = order_cost + 5"))
        before = self.cloud_digests()
        r = self.publish(self.run1)
        self.assertIn("same_batches_different_content", r["outcome"])
        self.assertEqual(self.cloud_digests(), before)

    def test_requires_explicit_publish_approval(self):
        for words in ("", "approve", f"approve {self.run1}", "publish", "yes publish it"):
            r = self.publish(self.run1, approval=words)
            self.assertTrue(r["outcome"].startswith("REFUSED at G3"), words)
        r = CP.publish(self.run1, "", APPROVAL.format(rid=self.run1), self.root, target=self.target())
        self.assertTrue(r["outcome"].startswith("REFUSED at G3"))
        self.assertFalse(self.cloud_db.exists())                        # cloud never contacted

    def test_only_reviewed_approved_promoted_runs(self):
        run = PL.stage("new_sales_02.csv", self.root)                    # staged, not reviewed
        self.assertTrue(self.publish(run.id)["outcome"].startswith("REFUSED at G1"))
        PL.record_review(run.id, "PASS", self.report, self.root)         # reviewed, not approved/promoted
        self.assertTrue(self.publish(run.id)["outcome"].startswith("REFUSED at G1"))
        self.assertEqual(self.status(run.id), "REVIEW_PASSED")            # status untouched
        self.assertFalse(self.cloud_db.exists())

    def test_reviewer_fail_run_cannot_be_published(self):
        run = PL.stage("new_sales_02.csv", self.root)
        PL.record_review(run.id, "FAIL", self.report, self.root)
        self.assertTrue(self.publish(run.id)["outcome"].startswith("REFUSED at G1"))

    def test_live_state_changed_after_promotion_refused(self):
        led = self.p.clean / "approved_batches.csv"
        led.write_text(led.read_text(encoding="utf-8") + "\n", encoding="utf-8")   # tamper after promotion
        r = self.publish(self.run1)
        self.assertTrue(r["outcome"].startswith("REFUSED at G2"))
        self.assertIn("MISMATCH", json.dumps(r["gates"]))

    def test_failure_during_copy_rolls_back(self):
        self.publish(self.run1)
        rid2 = self.promote_run2()
        before = self.cloud_digests()
        r = self.publish(rid2, _inject_failure="during_copy")
        self.assertEqual(r["outcome"], "FAILED during copy; rolled back, cloud unchanged")
        self.assertEqual(self.cloud_digests(), before)
        self.assertEqual(self.status(rid2), "PUBLISH_FAILED_ROLLED_BACK")
        self.assertEqual(self.publish(rid2)["outcome"], "PUBLISHED and verified")   # retry works

    def test_failed_verification_restores_backup(self):
        self.publish(self.run1)
        rid2 = self.promote_run2()
        before = self.cloud_digests()
        r = self.publish(rid2, _inject_failure="after_copy")
        self.assertEqual(r["outcome"], "FAILED verification; cloud restored from backup")
        self.assertTrue(r["restored_from_backup"])
        self.assertEqual(self.cloud_digests(), before)

    def test_dry_run_never_writes_and_never_changes_the_run_log(self):
        self.publish(self.run1)
        rid2 = self.promote_run2()
        before, log_before, status_before = self.cloud_digests(), self.log(rid2), self.status(rid2)
        r = CP.publish(rid2, root=self.root, target=self.target(), dry_run=True)
        self.assertTrue(r["outcome"].startswith("DRY RUN OK: would publish (behind)"))
        self.assertTrue(r["backup"]["matches_cloud"])
        self.assertEqual(self.cloud_digests(), before)
        self.assertEqual((self.log(rid2), self.status(rid2)), (log_before, status_before))

    def test_run_log_and_evidence_have_no_personal_paths(self):
        r = self.publish(self.run1)
        self.assertFalse(contains_personal_paths(self.log(self.run1)))
        self.assertFalse(contains_personal_paths(Path(r["evidence"]).read_text(encoding="utf-8")))
        self.assertFalse(contains_personal_paths(
            (self.p.runs / f"{self.run1}_reviewer_report.md").read_text(encoding="utf-8")))

    def test_compare_rules(self):
        d = {"t": (1, "a")}
        loc = {"ledger": ["a", "b"], "pipeline_status": {"analysis_as_of_date": "2026-11-30"}, "digests": d}
        def cl(ledger, digests=d, asof="2026-11-23"):
            return {"empty": False, "ledger": ledger, "pipeline_status": {"analysis_as_of_date": asof}, "digests": digests}
        self.assertEqual(CP.compare(loc, {"empty": True, "ledger": []}), "empty")
        self.assertEqual(CP.compare(loc, cl(["a"])), "behind")
        self.assertEqual(CP.compare(loc, cl(["a"], asof="2026-12-07")), "diverged")
        self.assertEqual(CP.compare(loc, cl(["a", "b"], asof="2026-11-30")), "identical")
        self.assertEqual(CP.compare(loc, cl(["a", "b"], {"t": (1, "z")})), "same_batches_different_content")
        self.assertEqual(CP.compare(loc, cl(["a", "b", "c"])), "ahead")
        self.assertEqual(CP.compare(loc, cl(["x"])), "diverged")


if __name__ == "__main__":
    unittest.main(verbosity=2)
