"""
Tests for the inventory analysis.

    .venv\\Scripts\\python.exe -m unittest checks.test_analysis -v

ModelTests use tiny hand-made inputs with answers worked out by hand.
ScenarioTests copy data/cleaned to a temporary folder and approve batches
THERE ONLY. The real data/cleaned ledger and data/raw are never changed.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks import rules as R  # noqa: E402
from checks.validate import Settings, sha256_file  # noqa: E402
from checks.verify_analysis import verify  # noqa: E402
from scripts import inventory_model as M  # noqa: E402
from scripts.analyze_inventory import run_analysis  # noqa: E402
from scripts.clean_data import promote_batch  # noqa: E402

D = date(2026, 11, 16)   # a Monday
FLAT = [1.0] * 7


def day(n: int) -> date:
    return D + timedelta(days=n)


class ModelTests(unittest.TestCase):

    def test_consumption_is_quantity_times_recipe(self):
        sales = pd.DataFrame({"sale_date": ["2026-11-16", "2026-11-16", "2026-11-17"],
                              "menu_item_id": ["M04", "M01", "M04"], "quantity": [2, 3, 1]})
        recipes = pd.DataFrame({"menu_item_id": ["M04", "M04", "M01"], "ingredient_id": ["ING01", "ING02", "ING01"],
                                "quantity_per_item": [18, 250, 18]})
        c = M.ingredient_consumption(sales, recipes).set_index(["sale_date", "ingredient_id"])["quantity_used"]
        self.assertEqual(c[("2026-11-16", "ING01")], 2 * 18 + 3 * 18)
        self.assertEqual(c[("2026-11-16", "ING02")], 500)
        self.assertEqual(c[("2026-11-17", "ING02")], 250)

    def test_average_uses_only_the_last_28_days(self):
        days = [day(-k) for k in range(40, 0, -1)]
        m = pd.DataFrame({"X": [1000.0 if d < day(-28) else 10.0 for d in days]}, index=days)
        self.assertAlmostEqual(M.average_daily_demand(m, D)["X"], 10.0)

    def test_average_refuses_incomplete_window(self):
        days = [day(-k) for k in range(20, 0, -1)]
        with self.assertRaises(ValueError):
            M.average_daily_demand(pd.DataFrame({"X": 1.0}, index=days), D)

    def test_weekday_index_averages_one_and_captures_weekends(self):
        days = [day(-k) for k in range(28, 0, -1)]
        m = pd.DataFrame({"X": [14.0 if d.weekday() >= 5 else 7.0 for d in days]}, index=days)
        idx = M.weekday_index(m)["X"].tolist()
        self.assertAlmostEqual(sum(idx) / 7, 1.0)
        self.assertAlmostEqual(idx[5] / idx[0], 2.0)
        f = M.daily_forecast(9.0, idx, D, 7)            # one of each weekday
        self.assertAlmostEqual(sum(q for _, q in f), 7 * 9.0)
        self.assertGreater(f[5][1], f[0][1])            # Saturday > Monday

    def test_fefo_uses_earliest_expiry_first(self):
        lots = [M.Lot("late", day(30), day(-1), 100), M.Lot("early", day(5), day(-10), 100)]
        r = M.simulate_fefo(lots, [(D, 60)], day(1))
        self.assertEqual(r.used["early"], 60)
        self.assertEqual(r.used["late"], 0)

    def test_lot_usable_on_expiry_date_then_wasted_never_used(self):
        lots = [M.Lot("a", D, day(-5), 50), M.Lot("b", day(10), day(-1), 100)]
        r = M.simulate_fefo(lots, [(D, 10), (day(1), 10)], day(2))
        self.assertEqual(r.used["a"], 10)               # usable on its expiration date
        self.assertEqual(r.wasted["a"], 40)             # expired at the start of the next day
        self.assertEqual(r.used["b"], 10)               # day 2 served from b, not from expired a
        self.assertEqual(r.total_waste, 40)

    def test_unmet_demand_recorded_and_stock_never_negative(self):
        r = M.simulate_fefo([M.Lot("a", day(30), D, 25)], [(D, 10), (day(1), 10), (day(2), 10)], day(3))
        self.assertEqual([d.unmet for d in r.days], [0, 0, 5])
        self.assertEqual(r.total_consumed, 25)
        self.assertTrue(all(d.usable_end >= 0 for d in r.days))
        self.assertEqual(r.remaining_total, 0)

    def test_reorder_point(self):
        self.assertEqual(M.reorder_point(100, 5, 200), 700)

    def test_order_quantity_moq_and_packs(self):
        self.assertEqual(M.order_quantity(120, 500, 250, 100, 60)[0], 500)    # MOQ wins
        self.assertEqual(M.order_quantity(1234, 500, 500, 100, 60)[0], 1500)  # round up to packs

    def test_order_quantity_capped_by_shelf_life(self):
        qty, notes = M.order_quantity(5000, 1000, 500, 480, 7)                # can use 3360 before expiry
        self.assertEqual(qty, 3000)
        self.assertTrue(any("shelf life" in n for n in notes))
        qty, notes = M.order_quantity(10, 24, 12, 2, 5)                       # MOQ 24 > 10 usable
        self.assertEqual(qty, 24)
        self.assertTrue(any("may expire" in n for n in notes))

    def test_classification(self):
        self.assertEqual(M.classify(700, 700, 700, 100), M.ORDER_NOW)
        self.assertEqual(M.classify(1000, 700, 700, 100), M.MONITOR)
        self.assertEqual(M.classify(3000, 700, 700, 100), M.SUFFICIENT)
        self.assertEqual(M.classify(6100, 700, 700, 100), M.OVERSTOCKED)

    def _params(self, **kw):
        base = dict(ingredient_id="X", ingredient_name="X", unit="g", unit_cost=0.01, shelf_life_days=30,
                    safety_stock=200, supplier_id="S", supplier_name="S", lead_time_days=2,
                    min_order_qty=500, pack_size=100)
        base.update(kw)
        return M.IngredientParams(**base)

    def test_order_now_with_hand_calculated_quantity(self):
        # avg 100/day, lead 2, SS 200 -> ROP 400. Stock 300 lasts 3 days of a 9-day coverage period.
        # unmet after arrival (days 2..8) = 700 - 100 (day 2 served) = 600; net = 600 + 200 - 0 = 800
        a = M.analyze_ingredient(self._params(), [M.Lot("a", day(60), D, 300)], 100, FLAT, D)
        self.assertEqual(a.row["status"], M.ORDER_NOW)
        self.assertAlmostEqual(a.row["net_requirement"], 800)
        self.assertEqual(a.row["recommended_order_qty"], 800)
        self.assertAlmostEqual(a.row["order_cost"], 8.0)
        self.assertEqual(a.row["shortage_risk"], "Medium")        # runs out on day 3, after arrival
        self.assertEqual(a.row["projected_stockout_date"], day(3).isoformat())

    def test_expiration_risk_is_separate_from_status(self):
        lots = [M.Lot("old", day(1), day(-20), 5000), M.Lot("new", day(200), D, 9000)]
        a = M.analyze_ingredient(self._params(), lots, 100, FLAT, D)
        self.assertEqual(a.row["status"], M.OVERSTOCKED)
        self.assertEqual(a.row["expiration_risk"], "High")
        self.assertAlmostEqual(a.row["projected_waste_7d"], 4800)       # 2 days used, rest expires
        self.assertAlmostEqual(a.row["effective_usable"], 14000 - 4800)

    def test_stockout_before_delivery_is_high_risk(self):
        a = M.analyze_ingredient(self._params(lead_time_days=5), [M.Lot("a", day(60), D, 150)], 100, FLAT, D)
        self.assertEqual(a.row["shortage_risk"], "High")
        self.assertAlmostEqual(a.row["unmet_before_arrival"], 350)


class ScenarioTests(unittest.TestCase):
    """Run the real pipeline code on an isolated copy of data/cleaned."""

    @classmethod
    def setUpClass(cls):
        cls.real_clean_fp = cls.fingerprint(R.CLEAN_DIR)
        cls.real_raw_fp = cls.fingerprint(R.RAW_DIR)

    @classmethod
    def tearDownClass(cls):
        assert cls.fingerprint(R.CLEAN_DIR) == cls.real_clean_fp, "real data/cleaned changed!"
        assert cls.fingerprint(R.RAW_DIR) == cls.real_raw_fp, "real data/raw changed!"

    @staticmethod
    def fingerprint(d: Path) -> dict:
        return {p.relative_to(d).as_posix(): sha256_file(p) for p in sorted(d.rglob("*")) if p.is_file()}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="coffee_analysis_"))
        self.clean = self.tmp / "cleaned"
        from checks.sandbox_utils import snapshot_clean_copy
        snapshot_clean_copy(self.clean)                     # 16 Nov snapshot state, regardless of official runs
        self.settings = Settings(clean_dir=self.clean, report_dir=self.tmp / "reports")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_with(self, *batches):
        for b in batches:
            self.assertEqual(promote_batch(b, self.settings)["status"], "APPROVED")
        out = self.tmp / ("out_" + "_".join(batches) if batches else "out_none")
        summary = run_analysis(self.clean, out)
        return summary, out, pd.read_csv(out / "ingredient_status.csv", keep_default_na=False)

    def assert_consistent(self, st: pd.DataFrame, out: Path):
        # stock conservation: snapshot = consumed + expired + usable (nothing created or lost)
        lhs = st["snapshot_quantity"]
        rhs = st["actual_consumed_since_snapshot"] + st["actual_expired_since_snapshot"] + st["usable_on_hand"]
        self.assertTrue(((lhs - rhs).abs() < 0.01).all())
        self.assertTrue((st["usable_on_hand"] >= 0).all())
        fc = pd.read_csv(out / "forecast_daily.csv")
        self.assertTrue((fc[["usable_start", "usable_end"]] >= 0).all().all())
        self.assertEqual(set(st["status"]) - {M.ORDER_NOW, M.MONITOR, M.SUFFICIENT, M.OVERSTOCKED}, set())

    def test_no_approved_batches_means_snapshot_is_untouched(self):
        s, out, st = self.run_with()
        self.assertEqual(s["as_of_date"], "2026-11-16")
        self.assertEqual(s["demand_window"], ["2026-10-19", "2026-11-15"])
        self.assertTrue((st["actual_consumed_since_snapshot"] == 0).all())     # history NOT deducted
        self.assertTrue(((st["usable_on_hand"] - st["snapshot_quantity"]).abs() < 1e-6).all())
        self.assert_consistent(st, out)

    def test_run1_scenario_deducts_week1_and_flags_shortages(self):
        s, out, st = self.run_with("new_sales_01.csv")
        self.assertEqual(s["as_of_date"], "2026-11-23")
        self.assertEqual(s["demand_window"], ["2026-10-26", "2026-11-22"])
        self.assert_consistent(st, out)
        by = st.set_index("ingredient_id")
        for i in ("ING01", "ING03", "ING10", "ING17"):        # planted shortages
            self.assertEqual(by.at[i, "status"], M.ORDER_NOW, i)
        for i in ("ING07", "ING08", "ING11", "ING20"):        # planted overstock
            self.assertEqual(by.at[i, "status"], M.OVERSTOCKED, i)
        orders = pd.read_csv(out / "order_recommendations.csv")
        self.assertEqual(s["order_count"], len(orders))
        self.assertAlmostEqual(s["total_order_cost"], round(orders["order_cost"].sum(), 2))
        self.assertTrue((orders["order_qty"] > 0).all())
        self.assertEqual(set(orders["ingredient_id"]), set(st.loc[st["status"] == M.ORDER_NOW, "ingredient_id"]))
        sup = pd.read_csv(self.clean / "suppliers.csv").set_index("ingredient_id")
        for o in orders.itertuples():
            self.assertGreaterEqual(o.order_qty, sup.at[o.ingredient_id, "min_order_qty"])
            self.assertAlmostEqual(o.order_qty % sup.at[o.ingredient_id, "pack_size"], 0)

    def test_run2_scenario_records_stockouts_without_negative_stock(self):
        s, out, st = self.run_with("new_sales_01.csv", "new_sales_02.csv")
        self.assertEqual(s["as_of_date"], "2026-11-30")
        self.assert_consistent(st, out)
        self.assertTrue(s["ingredients_with_actual_unmet_demand"])               # no deliveries assumed
        so = pd.read_csv(out / "stockouts.csv")
        actual = so[so["basis"].str.startswith("actual")]
        self.assertTrue((actual["unmet"] > 0).all())
        self.assertTrue(((actual["served"] + actual["unmet"] - actual["demand"]).abs() < 0.01).all())

    def test_independent_verification_matches_in_run1(self):
        _, out, _ = self.run_with("new_sales_01.csv")
        for i in ("ING01", "ING16", "ING02", "ING17"):
            _, checks = verify(i, self.clean, out)
            bad = [c for c in checks if not c[3]]
            self.assertEqual(bad, [], i)


if __name__ == "__main__":
    unittest.main(verbosity=2)
