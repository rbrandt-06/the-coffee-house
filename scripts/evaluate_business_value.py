"""
Step 11: business value verification (read-only on project data; writes only to work/evaluation/).

    .venv\\Scripts\\python.exe scripts/evaluate_business_value.py [--time-sandbox]

Goal 1  Shortage detection: predictions made BEFORE each week (16 Nov snapshot analysis, Run 1 analysis)
        vs. the shortages that then occurred in the approved sales replay. Both assume no deliveries,
        so the comparison is like-for-like.
Goal 2  Waste: isolated 14-day simulation (16-29 Nov) with identical real demand and identical starting
        stock; deliveries arrive after the supplier lead time. Baseline = manual weekly order-up-to-par
        (ignores expiry); recommended = the project's unchanged model (scripts/inventory_model.py).
Goal 3  Time: measured run timestamps + measured reviewer durations; optional fresh timed sandbox run.
        The 30-minute manual baseline is an assumption from the proposal, not a measurement.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import inventory_model as M  # noqa: E402
from scripts.analyze_inventory import build_params, load_inputs  # noqa: E402

OUT = ROOT / "work" / "evaluation"
RUN1, RUN2, RUN3 = ("2026-12-01_084306_new_sales_01", "2026-12-01_085538_new_sales_02",
                    "2026-12-01_085850_broken_sales")
SNAPSHOT = date(2026, 11, 16)
PERIOD_END = date(2026, 11, 29)                     # last day with approved sales
DECISIONS = [date(2026, 11, 16), date(2026, 11, 23)]
REVIEWER_SECONDS = {RUN1: 49.7, RUN2: 48.4}         # measured by Claude Code task metadata (duration_ms)


def d(s) -> date:
    return date.fromisoformat(str(s)[:10])


# ---------------------------------------------------------------------------
# Goal 1
# ---------------------------------------------------------------------------
def goal1() -> dict:
    windows = [  # (label, prediction source, window start, window end)
        ("Week 1 (16-22 Nov), predicted on 16 Nov", ROOT / "work" / "backups" / RUN1 / "output" / "stockouts.csv",
         date(2026, 11, 16), date(2026, 11, 22)),
        ("Week 2 (23-29 Nov), predicted on 23 Nov (Run 1)", ROOT / "work" / "staging" / RUN1 / "output" / "stockouts.csv",
         date(2026, 11, 23), date(2026, 11, 29)),
    ]
    actual = pd.read_csv(ROOT / "output" / "stockouts.csv")            # live = after Run 2 (16-29 Nov replay)
    actual = actual[actual["basis"].str.startswith("actual")].assign(day=lambda x: x["date"].map(d))
    rows, day_rows = [], []
    for label, src, a, b in windows:
        pred = pd.read_csv(src)
        pred = pred[pred["basis"].str.startswith("projected")].assign(day=lambda x: x["date"].map(d))
        pw = pred[(pred["day"] >= a) & (pred["day"] <= b) & (pred["unmet"] > 0)]
        aw = actual[(actual["day"] >= a) & (actual["day"] <= b) & (actual["unmet"] > 0)]
        ings = sorted(set(pw["ingredient_name"]) | set(aw["ingredient_name"]))
        for ing in ings:
            p, q = pw[pw["ingredient_name"] == ing], aw[aw["ingredient_name"] == ing]
            rows.append({"window": label, "ingredient": ing, "actual_shortage": not q.empty,
                         "predicted_shortage": not p.empty,
                         "actual_first_date": q["day"].min().isoformat() if not q.empty else "",
                         "predicted_first_date": p["day"].min().isoformat() if not p.empty else "",
                         "first_date_error_days": (p["day"].min() - q["day"].min()).days if not p.empty and not q.empty else "",
                         "actual_unmet": round(q["unmet"].sum(), 1), "predicted_unmet": round(p["unmet"].sum(), 1)})
        for day_ in pd.date_range(a, b).date:
            for ing in set(aw[aw["day"] == day_]["ingredient_name"]) | set(pw[pw["day"] == day_]["ingredient_name"]):
                day_rows.append({"window": label, "date": day_.isoformat(), "ingredient": ing,
                                 "actual": ing in set(aw[aw["day"] == day_]["ingredient_name"]),
                                 "predicted": ing in set(pw[pw["day"] == day_]["ingredient_name"])})
    ev = pd.DataFrame(rows)
    days = pd.DataFrame(day_rows)
    tp = int((ev.actual_shortage & ev.predicted_shortage).sum())
    fn = int((ev.actual_shortage & ~ev.predicted_shortage).sum())
    fp = int((~ev.actual_shortage & ev.predicted_shortage).sum())
    dtp = int((days.actual & days.predicted).sum())
    dfn = int((days.actual & ~days.predicted).sum())
    dfp = int((~days.actual & days.predicted).sum())
    ev.to_csv(OUT / "goal1_shortage_events.csv", index=False)
    days.to_csv(OUT / "goal1_shortage_days.csv", index=False)
    unverifiable = pd.read_csv(ROOT / "output" / "stockouts.csv")
    unverifiable = sorted(unverifiable[unverifiable["basis"].str.startswith("projected")]["ingredient_name"].unique())
    return {"events_detected": tp, "events_total": tp + fn, "detection_rate": tp / (tp + fn) if tp + fn else None,
            "missed": ev[ev.actual_shortage & ~ev.predicted_shortage][["window", "ingredient"]].to_dict("records"),
            "false_alarms": fp, "precision": tp / (tp + fp) if tp + fp else None,
            "day_detected": dtp, "day_total": dtp + dfn, "day_rate": dtp / (dtp + dfn) if dtp + dfn else None,
            "day_false_alarms": dfp,
            "mean_abs_first_date_error_days": float(pd.to_numeric(ev["first_date_error_days"], errors="coerce").abs().mean()),
            "not_yet_verifiable": {"window": "30 Nov - 6 Dec (Run 2 predictions)", "ingredients": unverifiable}}


# ---------------------------------------------------------------------------
# Goal 2
# ---------------------------------------------------------------------------
def simulate(policy: str, buffer: float = 1.25) -> dict:
    inp = load_inputs(ROOT / "data" / "cleaned")
    params = build_params(inp)
    ids = list(params)
    sales = pd.concat([inp["sales_history"]] + inp["batches"], ignore_index=True)
    cons = M.ingredient_consumption(sales, inp["recipes"])
    matrix = M.daily_matrix(cons, ids, d(inp["sales_history"]["sale_date"].min()), PERIOD_END)
    inv = inp["inventory"]
    lots = {i: [M.Lot(r.batch_id, d(r.expiration_date), d(r.received_date), float(r.quantity_on_hand))
                for r in inv[inv["ingredient_id"] == i].itertuples(index=False)] for i in ids}
    pending, orders = [], []
    waste = {i: 0.0 for i in ids}
    unmet = {i: 0.0 for i in ids}
    day = SNAPSHOT
    while day <= PERIOD_END:
        for arr, i, q, tag in [x for x in pending if x[0] == day]:
            lots[i].append(M.Lot(tag, day + timedelta(days=params[i].shelf_life_days), day, q))
        pending = [x for x in pending if x[0] != day]
        if day in DECISIONS:
            avg = M.average_daily_demand(matrix, day)                       # data known before `day`
            idx = M.weekday_index(matrix.loc[:day - timedelta(days=1)])
            for i in ids:
                p = params[i]
                on_order = [M.Lot(t, a + timedelta(days=p.shelf_life_days), a, q) for a, j, q, t in pending if j == i]
                if policy == "recommended":
                    an = M.analyze_ingredient(p, lots[i] + on_order, float(avg[i]), idx[i].tolist(), day)
                    qty = an.row["recommended_order_qty"] if an.row["status"] == M.ORDER_NOW else 0.0
                else:   # baseline: order up to par every week, expiring stock counted as available, no shelf cap
                    par = float(avg[i]) * (p.lead_time_days + M.REVIEW_PERIOD_DAYS) * buffer
                    position = sum(l.quantity for l in lots[i]) + sum(l.quantity for l in on_order)
                    qty = math.ceil(max(par - position, p.min_order_qty) / p.pack_size) * p.pack_size \
                        if position < par else 0.0
                if qty > 0:
                    arr = day + timedelta(days=max(1, p.lead_time_days))
                    pending.append((arr, i, qty, f"PO-{i}-{day:%m%d}"))
                    orders.append({"policy": policy, "decision_date": day.isoformat(), "ingredient": p.ingredient_name,
                                   "qty": qty, "unit": p.unit, "cost": qty * p.unit_cost, "arrives": arr.isoformat()})
        for i in ids:
            sim = M.simulate_fefo(lots[i], [(day, float(matrix.at[day, i]))], day + timedelta(days=1))
            waste[i] += sim.total_waste
            unmet[i] += sim.total_unmet
            lots[i] = sim.remaining_lots()
        day += timedelta(days=1)
    # Secondary (projected): stock left on 30 Nov that would expire unused in the next 7 days at forecast demand
    avg = M.average_daily_demand(matrix, PERIOD_END + timedelta(days=1))
    idx = M.weekday_index(matrix)
    at_risk = {}
    for i in ids:
        incoming = [M.Lot(t, a + timedelta(days=params[i].shelf_life_days), a, q) for a, j, q, t in pending if j == i]
        f = M.daily_forecast(float(avg[i]), idx[i].tolist(), PERIOD_END + timedelta(days=1), 7)
        at_risk[i] = M.simulate_fefo(lots[i] + incoming, f, PERIOD_END + timedelta(days=8)).total_waste
    cost = {i: params[i].unit_cost for i in ids}
    return {
        "policy": policy if policy == "recommended" else f"baseline (par x{buffer})",
        "orders": orders,
        "waste_cost": sum(waste[i] * cost[i] for i in ids),
        "waste_by_ingredient": {params[i].ingredient_name: round(waste[i] * cost[i], 2) for i in ids if waste[i] > 0},
        "unmet_value": sum(unmet[i] * cost[i] for i in ids),
        "unmet_ingredients": sorted(params[i].ingredient_name for i in ids if unmet[i] > 1e-9),
        "order_cost": sum(o["cost"] for o in orders),
        "end_stock_value": sum(sum(l.quantity for l in lots[i]) * cost[i] for i in ids),
        "end_at_risk_waste_cost": sum(at_risk[i] * cost[i] for i in ids),
    }


def goal2() -> dict:
    rec = simulate("recommended")
    bases = {b: simulate("baseline", b) for b in (1.0, 1.25, 1.5)}
    pd.DataFrame(rec["orders"] + [o for b in bases.values() for o in b["orders"]]).to_csv(
        OUT / "goal2_orders_by_policy.csv", index=False)
    rows = []
    for b in [rec] + list(bases.values()):
        rows.append({"policy": b["policy"], "orders_cost": round(b["order_cost"], 2),
                     "waste_cost_16_29_nov": round(b["waste_cost"], 2),
                     "projected_waste_next_7d_from_end_stock": round(b["end_at_risk_waste_cost"], 2),
                     "waste_total_incl_projected": round(b["waste_cost"] + b["end_at_risk_waste_cost"], 2),
                     "unmet_demand_value": round(b["unmet_value"], 2),
                     "ingredients_with_unmet_demand": len(b["unmet_ingredients"]),
                     "end_stock_value": round(b["end_stock_value"], 2)})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "goal2_policy_comparison.csv", index=False)
    primary = bases[1.25]

    def red(a, b):
        return (a - b) / a if a else None
    return {"table": rows, "recommended_waste_by_ingredient": rec["waste_by_ingredient"],
            "baseline_waste_by_ingredient": primary["waste_by_ingredient"],
            "reduction_observed_primary": red(primary["waste_cost"], rec["waste_cost"]),
            "reduction_incl_projected_primary": red(primary["waste_cost"] + primary["end_at_risk_waste_cost"],
                                                     rec["waste_cost"] + rec["end_at_risk_waste_cost"]),
            "reductions_by_buffer": {b: {"observed": red(x["waste_cost"], rec["waste_cost"]),
                                         "incl_projected": red(x["waste_cost"] + x["end_at_risk_waste_cost"],
                                                               rec["waste_cost"] + rec["end_at_risk_waste_cost"])}
                                     for b, x in bases.items()},
            "unmet": {"recommended": rec["unmet_ingredients"], "baseline_1.25": primary["unmet_ingredients"]}}


# ---------------------------------------------------------------------------
# Goal 3
# ---------------------------------------------------------------------------
def goal3(time_sandbox: bool) -> dict:
    runs = []
    for rid in (RUN1, RUN2):
        h = {x["status"]: datetime.fromisoformat(x["time"])
             for x in json.loads((ROOT / "work" / "staging" / rid / "run.json").read_text(encoding="utf-8"))["history"]}
        runs.append({"run": rid,
                     "stage_seconds": (h["STAGED"] - h["STARTED"]).total_seconds(),
                     "reviewer_seconds_measured": REVIEWER_SECONDS[rid],
                     "prep_to_recommendation_seconds": (h["REVIEW_PASSED"] - h["STARTED"]).total_seconds(),
                     "human_review_and_approval_seconds_upper_bound": (h["APPROVED"] - h["REVIEW_PASSED"]).total_seconds(),
                     "promotion_seconds": (h["PROMOTED"] - h["APPROVED"]).total_seconds(),
                     "end_to_end_seconds": (h["PROMOTED"] - h["STARTED"]).total_seconds()})
    h3 = {x["status"]: datetime.fromisoformat(x["time"])
          for x in json.loads((ROOT / "work" / "staging" / RUN3 / "run.json").read_text(encoding="utf-8"))["history"]}
    res = {"runs": runs, "run3_rejection_seconds": (h3["FAILED_VALIDATION"] - h3["STARTED"]).total_seconds(),
           "manual_baseline_minutes": 30, "manual_baseline_status": "ASSUMPTION from the project proposal; not measured"}
    if time_sandbox:
        from checks.sandbox_utils import snapshot_project
        from scripts import pipeline as PL
        tmp = Path(tempfile.mkdtemp(prefix="coffee_timing_"))
        try:
            root = snapshot_project(tmp / "project")
            t0 = time.perf_counter(); run = PL.stage("new_sales_01.csv", root); t1 = time.perf_counter()
            PL.summary(run.id, root); t2 = time.perf_counter()
            rep = tmp / "r.md"; rep.write_text("timing test", encoding="utf-8")
            PL.record_review(run.id, "PASS", rep, root)
            t3 = time.perf_counter(); PL.promote(run.id, "timing test", "timing test (isolated)", root); t4 = time.perf_counter()
            res["fresh_sandbox_timing_seconds"] = {"stage": round(t1 - t0, 2), "summary": round(t2 - t1, 2),
                                                   "promote_incl_checks_and_dashboard_render": round(t4 - t3, 2)}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    (OUT / "goal3_timing.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--time-sandbox", action="store_true")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"generated_at": datetime.now().isoformat(timespec="seconds"),
              "goal1": goal1(), "goal2": goal2(), "goal3": goal3(a.time_sandbox)}
    (OUT / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
