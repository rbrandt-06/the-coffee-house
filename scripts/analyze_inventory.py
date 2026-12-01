"""
Pipeline stage 4: inventory analysis (deterministic; see scripts/inventory_model.py for formulas).

    .venv\\Scripts\\python.exe scripts/analyze_inventory.py
    .venv\\Scripts\\python.exe scripts/analyze_inventory.py --clean-dir <dir> --output-dir <dir>

Reads ONLY data/cleaned/:
* sales_history.csv            -> demand estimates only (never deducted)
* new_sales/ batches listed in approved_batches.csv -> demand AND deducted from the snapshot
* inventory.csv (snapshot 2026-11-16, before opening)
Unapproved raw batches are ignored. No delivery is assumed for any order.

Writes to output/:
  ingredient_status.csv, order_recommendations.csv, forecast_daily.csv,
  expiring_inventory.csv, stockouts.csv, ingredient_consumption_daily.csv,
  analysis_summary.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import inventory_model as M  # noqa: E402

DEFAULT_CLEAN = ROOT / "data" / "cleaned"
DEFAULT_OUTPUT = ROOT / "output"


class AnalysisError(Exception):
    pass


def _read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, keep_default_na=False,
                       dtype={"transaction_id": str, "sale_date": str, "menu_item_id": str,
                              "ingredient_id": str, "batch_id": str, "supplier_id": str, "notes": str})


def _d(s) -> date:
    return date.fromisoformat(str(s))


def load_inputs(clean_dir: Path) -> dict:
    clean_dir = Path(clean_dir)
    cm_path = clean_dir / "cleaning_manifest.json"
    if not cm_path.exists():
        raise AnalysisError(f"{cm_path} not found; run scripts/clean_data.py first")
    snapshot = _d(json.loads(cm_path.read_text(encoding="utf-8"))["snapshot_date"])
    f = {n: _read(clean_dir / f"{n}.csv") for n in
         ("ingredients", "menu_items", "recipes", "suppliers", "inventory", "sales_history")}

    hist = f["sales_history"]
    if hist["inventory_eligible"].astype(str).ne("False").any() or max(hist["sale_date"]) >= snapshot.isoformat():
        raise AnalysisError("sales_history must be forecasting-only and dated before the snapshot")

    batches, expected = [], snapshot
    ledger_path = clean_dir / "approved_batches.csv"
    if ledger_path.exists():
        ledger = _read(ledger_path).sort_values("first_date")
        for row in ledger.itertuples(index=False):
            b = _read(clean_dir / "new_sales" / row.batch_file)
            if b["inventory_eligible"].astype(str).ne("True").any():
                raise AnalysisError(f"{row.batch_file} is not marked inventory_eligible")
            if _d(row.first_date) != expected or min(b["sale_date"]) != row.first_date:
                raise AnalysisError(f"approved batches are not contiguous from the snapshot at {row.batch_file}")
            batches.append(b)
            expected = _d(row.last_date) + timedelta(days=1)
    return {**f, "snapshot": snapshot, "as_of": expected, "batches": batches,
            "approved_batch_files": [str(b["source_file"].iloc[0]) for b in batches]}


def build_params(inp: dict) -> dict[str, M.IngredientParams]:
    sup = inp["suppliers"].set_index("ingredient_id")
    out = {}
    for r in inp["ingredients"].itertuples(index=False):
        s = sup.loc[r.ingredient_id]
        out[r.ingredient_id] = M.IngredientParams(
            r.ingredient_id, r.ingredient_name, r.unit, float(r.unit_cost), int(r.shelf_life_days),
            float(r.safety_stock), s["supplier_id"], s["supplier_name"], int(s["lead_time_days"]),
            float(s["min_order_qty"]), float(s["pack_size"]))
    return out


def run_analysis(clean_dir: Path = DEFAULT_CLEAN, output_dir: Path = DEFAULT_OUTPUT) -> dict:
    inp = load_inputs(clean_dir)
    snapshot, as_of = inp["snapshot"], inp["as_of"]
    ids = inp["ingredients"]["ingredient_id"].tolist()
    params = build_params(inp)
    rec = inp["recipes"]

    # Demand: history + approved batches
    approved = pd.concat(inp["batches"], ignore_index=True) if inp["batches"] else inp["sales_history"].iloc[0:0]
    all_sales = pd.concat([inp["sales_history"], approved], ignore_index=True)
    cons = M.ingredient_consumption(all_sales, rec)
    matrix = M.daily_matrix(cons, ids, _d(min(inp["sales_history"]["sale_date"])), as_of - timedelta(days=1))
    avg = M.average_daily_demand(matrix, as_of)
    widx = M.weekday_index(matrix)

    # Actual replay: ONLY approved sales since the snapshot are deducted (FEFO)
    replay_days = [snapshot + timedelta(days=k) for k in range((as_of - snapshot).days)]
    approved_matrix = M.daily_matrix(M.ingredient_consumption(approved, rec), ids, snapshot,
                                     as_of - timedelta(days=1)) if replay_days else None

    inv = inp["inventory"]
    status_rows, orders, forecast_rows, expiring_rows, stockout_rows = [], [], [], [], []
    for i in ids:
        p = params[i]
        lots = [M.Lot(r.batch_id, _d(r.expiration_date), _d(r.received_date), float(r.quantity_on_hand))
                for r in inv[inv["ingredient_id"] == i].itertuples(index=False)]
        demand = [(d, float(approved_matrix.at[d, i])) for d in replay_days] if replay_days else []
        replay = M.simulate_fefo(lots, demand, as_of)

        a = M.analyze_ingredient(p, replay.remaining_lots(), float(avg[i]), widx[i].tolist(), as_of)
        row = {**a.row,
               "snapshot_quantity": sum(l.quantity for l in lots),
               "actual_consumed_since_snapshot": replay.total_consumed,
               "actual_unmet_since_snapshot": replay.total_unmet,
               "actual_expired_since_snapshot": replay.total_waste,
               "actual_waste_cost_since_snapshot": replay.total_waste * p.unit_cost}
        status_rows.append(row)
        if a.order:
            orders.append(a.order)
        for d, q in a.forecast:
            day = next(x for x in a.sim7.days if x.day == d)
            forecast_rows.append({"ingredient_id": i, "ingredient_name": p.ingredient_name, "unit": p.unit,
                                  "date": d.isoformat(), "weekday": d.strftime("%a"),
                                  "forecast_demand": q, "usable_start": day.usable_start,
                                  "consumed": day.consumed, "expired": day.expired, "unmet": day.unmet,
                                  "usable_end": day.usable_end})
        expiring_rows += a.expiring
        for l in replay.lots:
            if replay.wasted[l.batch_id] > M.EPS:
                expiring_rows.append({"basis": "actual (approved sales replay)", "ingredient_id": i,
                                      "ingredient_name": p.ingredient_name, "batch_id": l.batch_id,
                                      "unit": p.unit, "expiration_date": l.expiration_date.isoformat(),
                                      "days_until_expiry": (l.expiration_date - as_of).days,
                                      "quantity_at_as_of": 0.0, "used_before_expiry": replay.used[l.batch_id],
                                      "waste_qty": replay.wasted[l.batch_id],
                                      "waste_cost": replay.wasted[l.batch_id] * p.unit_cost})
        for basis, sim in (("actual (approved sales)", replay), ("projected (next 7 days)", a.sim7)):
            for d in sim.days:
                if d.unmet > M.EPS:
                    stockout_rows.append({"basis": basis, "date": d.day.isoformat(), "ingredient_id": i,
                                          "ingredient_name": p.ingredient_name, "unit": p.unit,
                                          "demand": d.demand, "served": d.consumed, "unmet": d.unmet})

    names = dict(zip(inp["ingredients"]["ingredient_id"], inp["ingredients"]["ingredient_name"]))
    units = dict(zip(inp["ingredients"]["ingredient_id"], inp["ingredients"]["unit"]))
    approved_dates = set(approved["sale_date"]) if len(approved) else set()
    cons_out = cons.assign(ingredient_name=cons["ingredient_id"].map(names), unit=cons["ingredient_id"].map(units),
                           inventory_eligible=cons["sale_date"].isin(approved_dates))
    cons_out = cons_out.sort_values(["sale_date", "ingredient_id"])

    status = pd.DataFrame(status_rows)
    first = ["ingredient_id", "ingredient_name", "unit", "as_of_date", "status", "shortage_risk",
             "expiration_risk", "snapshot_quantity", "actual_consumed_since_snapshot",
             "actual_unmet_since_snapshot", "actual_expired_since_snapshot", "actual_waste_cost_since_snapshot"]
    status = status[first + [c for c in status.columns if c not in first]]
    order_cols = ["ingredient_id", "ingredient_name", "supplier_id", "supplier_name", "order_date",
                  "expected_arrival", "order_qty", "unit", "pack_size", "packs", "unit_cost", "order_cost",
                  "reason", "notes"]
    tables = {
        "ingredient_status.csv": status,
        "order_recommendations.csv": pd.DataFrame(orders, columns=order_cols),
        "forecast_daily.csv": pd.DataFrame(forecast_rows),
        "expiring_inventory.csv": pd.DataFrame(expiring_rows, columns=[
            "basis", "ingredient_id", "ingredient_name", "batch_id", "unit", "expiration_date",
            "days_until_expiry", "quantity_at_as_of", "used_before_expiry", "waste_qty", "waste_cost"]),
        "stockouts.csv": pd.DataFrame(stockout_rows, columns=[
            "basis", "date", "ingredient_id", "ingredient_name", "unit", "demand", "served", "unmet"]),
        "ingredient_consumption_daily.csv": cons_out[["sale_date", "ingredient_id", "ingredient_name", "unit",
                                                      "quantity_used", "inventory_eligible"]],
    }

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "snapshot_date": snapshot.isoformat(), "as_of_date": as_of.isoformat(),
        "approved_batches": inp["approved_batch_files"],
        "demand_window": [(as_of - timedelta(days=M.DEMAND_WINDOW_DAYS)).isoformat(),
                          (as_of - timedelta(days=1)).isoformat()],
        "forecast_horizon": [as_of.isoformat(), (as_of + timedelta(days=M.FORECAST_DAYS - 1)).isoformat()],
        "status_counts": status["status"].value_counts().to_dict(),
        "shortage_risk_counts": status["shortage_risk"].value_counts().to_dict(),
        "expiration_risk_counts": status["expiration_risk"].value_counts().to_dict(),
        "order_count": len(orders),
        "total_order_cost": round(sum(o["order_cost"] for o in orders), 2),
        "projected_waste_cost_7d": round(float(status["projected_waste_cost_7d"].sum()), 2),
        "actual_waste_cost_since_snapshot": round(float(status["actual_waste_cost_since_snapshot"].sum()), 2),
        "ingredients_with_actual_unmet_demand": status.loc[status["actual_unmet_since_snapshot"] > M.EPS,
                                                           "ingredient_id"].tolist(),
        "assumptions": {
            "demand_window_days": M.DEMAND_WINDOW_DAYS, "forecast_days": M.FORECAST_DAYS,
            "review_period_days": M.REVIEW_PERIOD_DAYS, "overstock_days": M.OVERSTOCK_DAYS,
            "inventory_consumption": "FEFO; lots usable through expiration_date; expired stock never used",
            "deliveries": "none assumed",
            "unmet_demand": "recorded separately; physical stock never negative",
        },
    }

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        with open(out / name, "w", newline="", encoding="utf-8") as fh:
            df.round(4).to_csv(fh, index=False)
    (out / "analysis_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic inventory analysis (reads data/cleaned only).")
    ap.add_argument("--clean-dir", type=Path, default=DEFAULT_CLEAN)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = ap.parse_args(argv)
    try:
        s = run_analysis(args.clean_dir, args.output_dir)
    except (AnalysisError, ValueError) as exc:
        print(f"ANALYSIS STOPPED: {exc}")
        return 1
    print(json.dumps({k: v for k, v in s.items() if k != "assumptions"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
