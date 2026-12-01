"""
Dashboard tests: run app/app.py headlessly (streamlit.testing AppTest) and compare
what it displays with the database.

    .venv\\Scripts\\python.exe -m unittest checks.test_dashboard -v

The real output/coffee_house.db is only read. Scenario/empty databases are
temporary files; no batch is approved in the real data.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks import rules as R  # noqa: E402
from checks.validate import Settings, sha256_file  # noqa: E402
from scripts.analyze_inventory import run_analysis  # noqa: E402
from scripts.clean_data import promote_batch  # noqa: E402
from scripts.load_database import DEFAULT_SQLITE, ENV_VAR, load_database, make_engine, metadata  # noqa: E402

APP = str(ROOT / "app" / "app.py")
STATUS_RANK = {"Order Now": 0, "Monitor": 1, "Sufficient Stock": 2, "Overstocked": 3}


def run_app(url: str) -> AppTest:
    os.environ[ENV_VAR] = url
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    return at


def metrics(at: AppTest) -> dict:
    return {m.label: m.value for m in at.metric}


def table(at: AppTest, column: str):
    """The displayed dataframe that has the given column (tables are found by content, not position)."""
    for d in at.dataframe:
        if column in d.value.columns:
            return d.value
    raise AssertionError(f"no table with column {column!r}")


def page_text(at: AppTest) -> str:
    return " ".join(m.value for m in at.markdown)


def db_one(path: Path, sql: str):
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as c:
        return c.execute(sql).fetchone()[0]


def db_all(path: Path, sql: str):
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as c:
        return c.execute(sql).fetchall()


class DashboardTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.old_env = os.environ.get(ENV_VAR)
        cls.tmp = Path(tempfile.mkdtemp(prefix="coffee_dash_"))

    @classmethod
    def tearDownClass(cls):
        os.environ.pop(ENV_VAR, None)
        if cls.old_env is not None:
            os.environ[ENV_VAR] = cls.old_env
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def scenario_db(self, *batches: str) -> Path:
        """Sandbox copy of data/cleaned with batches approved THERE only, analysed and loaded."""
        name = "_".join(b[:-4] for b in batches) or "none"
        clean, out = self.tmp / f"cleaned_{name}", self.tmp / f"out_{name}"
        if clean.exists():
            shutil.rmtree(clean)
        from checks.sandbox_utils import snapshot_clean_copy
        snapshot_clean_copy(clean)                          # 16 Nov snapshot state, regardless of official runs
        for b in batches:
            promote_batch(b, Settings(clean_dir=clean, report_dir=self.tmp / "reports"))
        run_analysis(clean, out)
        db = self.tmp / f"scenario_{name}.db"
        load_database(clean, out, f"sqlite:///{db.as_posix()}")
        return db

    # --- real local database ------------------------------------------------
    def test_real_database_numbers_match(self):
        db = DEFAULT_SQLITE
        self.assertTrue(db.exists(), "run scripts/load_database.py first")
        before = sha256_file(db)
        at = run_app(f"sqlite:///{db.as_posix()}")
        self.assertFalse(at.exception, [e.value for e in at.exception])
        m = metrics(at)
        self.assertEqual(int(m["Ingredients to order now"]),
                         db_one(db, "SELECT COUNT(*) FROM ingredient_status WHERE status='Order Now'"))
        self.assertEqual(m["Estimated ordering cost"],
                         f"${db_one(db, 'SELECT COALESCE(SUM(order_cost),0) FROM order_recommendations'):,.2f}")
        self.assertEqual(m["Projected waste cost (7 days)"],
                         f"${db_one(db, 'SELECT SUM(projected_waste_cost_7d) FROM ingredient_status'):,.2f}")
        self.assertEqual(int(m["Projected stockouts (next 7 days)"]),
                         db_one(db, "SELECT COUNT(DISTINCT ingredient_id) FROM stockouts WHERE basis LIKE 'projected%'"))
        self.assertEqual(int(m["Stockouts so far (actual)"]),
                         db_one(db, "SELECT COUNT(DISTINCT ingredient_id) FROM stockouts WHERE basis LIKE 'actual%'"))
        text = page_text(at)                                # state-agnostic: compare with pipeline_status
        as_of = date.fromisoformat(db_one(db, "SELECT value FROM pipeline_status WHERE key='analysis_as_of_date'"))
        self.assertIn(f"Inventory as of</b> {as_of:%a %d %b %Y}", text)
        latest = db_one(db, "SELECT value FROM pipeline_status WHERE key='latest_approved_batch'")
        self.assertIn(f"Latest approved sales batch</b> {latest if latest != 'none' else 'None yet'}", text)
        if db_one(db, "SELECT COUNT(*) FROM order_recommendations") == 0:
            self.assertTrue(any("No orders needed" in s.value for s in at.success))
        else:
            self.assertEqual(len(table(at, "Priority")), db_one(db, "SELECT COUNT(*) FROM order_recommendations"))
        if db_one(db, "SELECT COUNT(*) FROM stockouts WHERE basis LIKE 'actual%'") == 0:
            self.assertTrue(any("No stockouts have happened so far" in s.value for s in at.success))
        else:
            self.assertTrue(any("already ran short" in e.value for e in at.error))
        self.assertEqual(len(table(at, "Days remaining")), 20)
        self.assertEqual(sha256_file(db), before, "dashboard must not modify the database")

    def test_stockout_watch_shows_projected_without_hover(self):
        db = DEFAULT_SQLITE
        at = run_app(f"sqlite:///{db.as_posix()}")
        so = table(at, "Shortfall")
        for ing, unit, first, unmet in db_all(db, """
                SELECT ingredient_name, unit, MIN(date), SUM(unmet) FROM stockouts
                WHERE basis LIKE 'projected%' GROUP BY ingredient_id"""):
            row = so[(so["Ingredient"] == ing) & (so["Type"] == "Projected (next 7 days)")].iloc[0]
            self.assertEqual(row["Shortfall"], f"{unmet:,.0f} {unit}")
            self.assertTrue(row["Shortage date"].endswith(date.fromisoformat(first).strftime("%d %b %Y")))

    def test_inventory_sorted_by_urgency_and_formatted(self):
        at = run_app(f"sqlite:///{DEFAULT_SQLITE.as_posix()}")
        inv = table(at, "Days remaining")
        ranks = [STATUS_RANK[s] for s in inv["Status"]]
        self.assertEqual(ranks, sorted(ranks))
        self.assertTrue(all(v == "–" or v.split()[0].replace(",", "").replace(".", "").isdigit()
                            for v in inv["Usable stock"]))
        self.assertFalse(any("." in v.split()[0] and len(v.split()[0].split(".")[1]) > 1 for v in inv["Reorder point"]))

    def test_filters(self):
        db = DEFAULT_SQLITE
        at = run_app(f"sqlite:///{db.as_posix()}")
        n_monitor = db_one(db, "SELECT COUNT(*) FROM ingredient_status WHERE status='Monitor'")
        status_filter = next(w for w in at.multiselect if w.label == "Status")
        status_filter.set_value(["Monitor"]).run()
        self.assertEqual(len(table(at, "Days remaining")), n_monitor)
        self.assertEqual(set(table(at, "Days remaining")["Status"]), {"Monitor"})
        one = db_one(db, "SELECT ingredient_name FROM ingredient_status WHERE status='Monitor' "
                         "ORDER BY ingredient_name LIMIT 1")      # whatever is on Monitor in the live data
        ing_filter = next(w for w in at.multiselect if w.label == "Ingredient")
        ing_filter.set_value([one]).run()
        self.assertEqual(list(table(at, "Days remaining")["Ingredient"]), [one])

    def test_forecast_selector_shows_database_values(self):
        db = DEFAULT_SQLITE
        at = run_app(f"sqlite:///{db.as_posix()}")
        at.selectbox[0].set_value("Espresso Beans").run()
        self.assertFalse(at.exception)
        avg = db_one(db, "SELECT avg_daily_demand_28d FROM ingredient_status WHERE ingredient_id='ING01'")
        self.assertEqual(metrics(at)["Average daily demand (last 28 days)"], f"{avg:,.0f} g")

    # --- scenario databases (sandbox approval only) -------------------------------
    def test_orders_scenario_displays_prioritized_orders(self):
        db = self.scenario_db("new_sales_01.csv")
        at = run_app(f"sqlite:///{db.as_posix()}")
        self.assertFalse(at.exception)
        m = metrics(at)
        self.assertIn("Latest approved sales batch</b> new_sales_01.csv", page_text(at))
        self.assertEqual(m["Estimated ordering cost"],
                         f"${db_one(db, 'SELECT SUM(order_cost) FROM order_recommendations'):,.2f}")
        orders = table(at, "Priority")
        self.assertEqual(len(orders), db_one(db, "SELECT COUNT(*) FROM order_recommendations"))
        self.assertTrue(orders["Priority"].is_monotonic_increasing)          # urgent first
        self.assertTrue(orders["Priority"].iloc[0].startswith("1"))
        self.assertTrue(any("urgent" in e.value for e in at.error))

    def test_actual_and_projected_stockouts_are_separated(self):
        db = self.scenario_db("new_sales_01.csv", "new_sales_02.csv")
        at = run_app(f"sqlite:///{db.as_posix()}")
        self.assertFalse(at.exception)
        n_actual = db_one(db, "SELECT COUNT(DISTINCT ingredient_id) FROM stockouts WHERE basis LIKE 'actual%'")
        self.assertGreater(n_actual, 0)
        self.assertEqual(int(metrics(at)["Stockouts so far (actual)"]), n_actual)
        so = table(at, "Shortfall")
        self.assertEqual((so["Type"] == "Already happened").sum(), n_actual)
        self.assertEqual(list(so["Type"]), sorted(so["Type"], key=lambda t: t != "Already happened"))
        self.assertTrue(any("already ran short" in e.value for e in at.error))

    # --- graceful handling ----------------------------------------------------------
    def test_empty_tables_do_not_crash(self):
        db = self.tmp / "empty.db"
        eng = make_engine(f"sqlite:///{db.as_posix()}")
        metadata.create_all(eng)
        eng.dispose()
        at = run_app(f"sqlite:///{db.as_posix()}")
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertTrue(at.warning)

    def test_missing_database_shows_message(self):
        at = run_app(f"sqlite:///{(self.tmp / 'nope.db').as_posix()}")
        self.assertFalse(at.exception)
        self.assertTrue(any("not available" in e.value for e in at.error))

    def test_unconfigured_remote_url_refused_without_leaking_details(self):
        # A remote URL that does NOT come from the [mysql] secrets section is still refused,
        # and the error never shows the password, user or host.
        at = run_app("mysql+pymysql://fakeuser9:Pw-Xq7z!k@db.example.com/fakedb9")
        self.assertFalse(at.exception)
        self.assertTrue(any("not available" in e.value for e in at.error))
        for leaked in ("Pw-Xq7z", "db.example.com", "fakeuser9", "fakedb9"):
            self.assertFalse(any(leaked in e.value for e in at.error), leaked)


if __name__ == "__main__":
    unittest.main(verbosity=2)
