"""
Database tests (temporary SQLite files only; output/coffee_house.db is not touched).

    .venv\\Scripts\\python.exe -m unittest checks.test_database -v
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, insert, select, text
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks import rules as R  # noqa: E402
from checks.validate import Settings  # noqa: E402
from checks.verify_database import verify  # noqa: E402
from scripts.analyze_inventory import run_analysis  # noqa: E402
from scripts.clean_data import promote_batch  # noqa: E402
from scripts.load_database import (ENV_VAR, TABLES, LoadError, describe_url, load_database,  # noqa: E402
                                   make_engine, metadata, resolve_url)


class DatabaseTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="coffee_db_"))
        self.url = f"sqlite:///{(self.tmp / 'test.db').as_posix()}"
        self.clean = self.tmp / "cleaned"
        self.out = self.tmp / "output"
        from checks.sandbox_utils import snapshot_clean_copy
        snapshot_clean_copy(self.clean)                     # 16 Nov snapshot state, regardless of official runs
        run_analysis(self.clean, self.out)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self):
        return load_database(self.clean, self.out, self.url)

    def state(self) -> dict:
        """Full content of every table, for before/after comparison."""
        eng = create_engine(self.url)
        with eng.connect() as c:
            s = {t.name: sorted(map(tuple, c.execute(select(t)).all()), key=repr) for t in metadata.sorted_tables}
        eng.dispose()
        return s

    def edit(self, path: Path, fn):
        df = fn(pd.read_csv(path, dtype=str, keep_default_na=False))
        with open(path, "w", newline="", encoding="utf-8") as fh:
            df.to_csv(fh, index=False)

    # --- creation and verification -------------------------------------------
    def test_load_matches_sources_cell_by_cell(self):
        out = self.load()
        self.assertEqual(out["rows"]["sales"], 19166)
        self.assertEqual(out["status"]["latest_approved_batch"], "none")
        r = verify(self.url, self.clean, self.out)
        self.assertTrue(r["ok"], [t for t in r["tables"] if not t["ok"]] + [c for c in r["checks"] if not c["ok"]])

    def test_repeated_load_creates_no_duplicates(self):
        self.load()
        first = self.state()
        self.load()
        second = self.state()
        first.pop("pipeline_status"), second.pop("pipeline_status")   # timestamps differ
        self.assertEqual(first, second)
        self.assertTrue(verify(self.url, self.clean, self.out)["ok"])

    def test_primary_and_foreign_keys_enforced(self):
        self.load()
        eng = make_engine(self.url)
        with self.assertRaises(IntegrityError), eng.begin() as c:   # duplicate transaction
            row = dict(c.execute(select(TABLES["sales"]).limit(1)).mappings().one())
            c.execute(insert(TABLES["sales"]), row)
        with self.assertRaises(IntegrityError), eng.begin() as c:   # unknown ingredient
            c.execute(insert(TABLES["recipes"]), {"menu_item_id": "M01", "ingredient_id": "ING99",
                                                  "quantity_per_item": 1.0, "unit": "g"})
        eng.dispose()

    # --- failed updates keep the previous valid state --------------------------
    def assert_failed_load_keeps_state(self, message_part: str):
        before = self.state()
        with self.assertRaises(LoadError) as ctx:
            self.load()
        self.assertIn(message_part, str(ctx.exception))
        self.assertEqual(self.state(), before)

    def test_duplicate_transaction_rolls_back(self):
        self.load()
        self.edit(self.clean / "sales_history.csv", lambda d: pd.concat([d, d.iloc[[5]]], ignore_index=True))
        self.assert_failed_load_keeps_state("rolled back")

    def test_late_foreign_key_failure_rolls_back_everything(self):
        self.load()
        # stockouts is loaded after the deletes and after most inserts
        self.edit(self.out / "stockouts.csv", lambda d: pd.concat([d, d.iloc[[0]].assign(ingredient_id="ING99")]))
        self.assert_failed_load_keeps_state("rolled back")

    def test_bad_value_rejected_before_writing(self):
        self.load()
        self.edit(self.out / "ingredient_status.csv", lambda d: d.assign(reorder_point="abc"))
        self.assert_failed_load_keeps_state("cannot store value")

    def test_stale_analysis_rejected(self):
        self.load()
        settings = Settings(clean_dir=self.clean, report_dir=self.tmp / "reports")
        self.assertEqual(promote_batch("new_sales_01.csv", settings)["status"], "APPROVED")  # sandbox only
        self.assert_failed_load_keeps_state("out of date")

    # --- approved batches (sandbox) ----------------------------------------------
    def test_approved_batch_loaded_after_reanalysis(self):
        settings = Settings(clean_dir=self.clean, report_dir=self.tmp / "reports")
        promote_batch("new_sales_01.csv", settings)
        run_analysis(self.clean, self.out)
        out = self.load()
        self.assertEqual(out["rows"]["sales"], 19166 + 1489)
        self.assertEqual(out["status"]["latest_approved_batch"], "new_sales_01.csv")
        self.assertEqual(out["status"]["analysis_as_of_date"], "2026-11-23")
        self.assertTrue(verify(self.url, self.clean, self.out)["ok"])

    # --- connection switching ----------------------------------------------------
    def test_url_switching_and_phase1_guard(self):
        old = os.environ.get(ENV_VAR)
        try:
            os.environ[ENV_VAR] = self.url
            self.assertEqual(resolve_url(), self.url)
        finally:
            os.environ.pop(ENV_VAR) if old is None else os.environ.__setitem__(ENV_VAR, old)
        remote = "mysql+pymysql://user:secret@db.example.com/coffee"
        self.assertNotIn("secret", describe_url(remote))
        with self.assertRaises(LoadError):           # Phase 1: never connect to a remote database
            make_engine(remote)

    def test_schema_compiles_for_mysql(self):
        from sqlalchemy.dialects import mysql
        from sqlalchemy.schema import CreateTable
        for t in metadata.sorted_tables:
            ddl = str(CreateTable(t).compile(dialect=mysql.dialect()))
            self.assertIn("CREATE TABLE", ddl)
        self.assertIn("DOUBLE", str(CreateTable(TABLES["ingredients"]).compile(dialect=mysql.dialect())))


if __name__ == "__main__":
    unittest.main(verbosity=2)
