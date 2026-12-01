"""
Independent verification of the inventory analysis for selected ingredients.

Recomputes every figure from data/cleaned using ONLY the Python standard
library (csv, datetime). It does not import scripts/inventory_model.py or
pandas, so a bug in the model cannot hide itself. Results are compared with
output/ingredient_status.csv and written as a worked calculation.

    .venv\\Scripts\\python.exe checks/verify_analysis.py                    # ING01, ING16
    .venv\\Scripts\\python.exe checks/verify_analysis.py ING02 ING17 --clean-dir X --output-dir Y
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOL = 0.01


def rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def fefo(lots: list[list], demand: list[tuple[date, float]], close: date):
    """lots: [expiration, received, batch_id, qty] (mutated). Returns (served, unmet_by_day, waste)."""
    lots.sort(key=lambda x: (x[0], x[1], x[2]))
    served = waste = 0.0
    unmet = []
    for day, need in demand:
        for lot in lots:
            if lot[0] < day and lot[3] > 0:
                waste += lot[3]
                lot[3] = 0.0
        left = need
        for lot in lots:
            take = min(lot[3], left)
            lot[3] -= take
            left -= take
        served += need - left
        unmet.append(left if left > 1e-9 else 0.0)
    for lot in lots:
        if lot[0] < close and lot[3] > 0:
            waste += lot[3]
            lot[3] = 0.0
    return served, unmet, waste


def verify(ing_id: str, clean: Path, output: Path) -> tuple[list[str], list[tuple]]:
    snap = date.fromisoformat(json.loads((clean / "cleaning_manifest.json").read_text())["snapshot_date"])
    ing = next(r for r in rows(clean / "ingredients.csv") if r["ingredient_id"] == ing_id)
    sup = next(r for r in rows(clean / "suppliers.csv") if r["ingredient_id"] == ing_id)
    recipe = {r["menu_item_id"]: float(r["quantity_per_item"]) for r in rows(clean / "recipes.csv")
              if r["ingredient_id"] == ing_id}

    ledger = rows(clean / "approved_batches.csv") if (clean / "approved_batches.csv").exists() else []
    hist = rows(clean / "sales_history.csv")
    approved = [s for b in ledger for s in rows(clean / "new_sales" / b["batch_file"])]
    as_of = max((date.fromisoformat(b["last_date"]) for b in ledger), default=snap - timedelta(days=1)) + timedelta(days=1)

    usage: dict[date, float] = {}
    for s in hist + approved:
        if s["menu_item_id"] in recipe:
            d = date.fromisoformat(s["sale_date"])
            usage[d] = usage.get(d, 0.0) + int(s["quantity"]) * recipe[s["menu_item_id"]]
    first = min(date.fromisoformat(s["sale_date"]) for s in hist)
    all_days = [first + timedelta(days=k) for k in range((as_of - first).days)]

    avg = sum(usage.get(as_of - timedelta(days=k), 0.0) for k in range(1, 29)) / 28
    wd_means = []
    for w in range(7):
        vals = [usage.get(d, 0.0) for d in all_days if d.weekday() == w]
        wd_means.append(sum(vals) / len(vals))
    idx = [m / (sum(wd_means) / 7) for m in wd_means]
    fc = lambda start, n: [(start + timedelta(days=k), avg * idx[(start + timedelta(days=k)).weekday()])  # noqa: E731
                           for k in range(n)]

    lots = [[date.fromisoformat(r["expiration_date"]), date.fromisoformat(r["received_date"]), r["batch_id"],
             float(r["quantity_on_hand"])] for r in rows(clean / "inventory.csv") if r["ingredient_id"] == ing_id]
    snapshot_qty = sum(l[3] for l in lots)
    replay_days = [snap + timedelta(days=k) for k in range((as_of - snap).days)]
    approved_use = {}
    for s in approved:
        if s["menu_item_id"] in recipe:
            d = date.fromisoformat(s["sale_date"])
            approved_use[d] = approved_use.get(d, 0.0) + int(s["quantity"]) * recipe[s["menu_item_id"]]
    a_served, a_unmet, a_waste = fefo(lots, [(d, approved_use.get(d, 0.0)) for d in replay_days], as_of)
    usable = sum(l[3] for l in lots)

    lead, ss = int(sup["lead_time_days"]), float(ing["safety_stock"])
    f7 = fc(as_of, 7)
    _, u7, w7 = fefo([l[:] for l in lots], f7, as_of + timedelta(days=7))
    cover = lead + 7
    lots_c = [l[:] for l in lots]
    _, uc, wc = fefo(lots_c, fc(as_of, cover), as_of + timedelta(days=cover))
    left_end = sum(l[3] for l in lots_c)
    rop = avg * lead + ss
    eff = usable - wc
    f7_total = sum(q for _, q in f7)
    net = sum(uc[lead:]) + ss - left_end
    if eff <= rop + 1e-9:
        status = "Order Now"
    elif eff <= rop + f7_total + 1e-9:
        status = "Monitor"
    elif eff / avg > 60:
        status = "Overstocked"
    else:
        status = "Sufficient Stock"
    qty = 0.0
    moq, pack, shelf = float(sup["min_order_qty"]), float(sup["pack_size"]), int(ing["shelf_life_days"])
    if status == "Order Now":
        qty = math.ceil(max(net, moq) / pack - 1e-9) * pack
        cap = avg * shelf
        if qty > cap + 1e-9:
            qty = min(qty, max(moq, math.floor(cap / pack + 1e-9) * pack))
    cost = qty * float(ing["unit_cost"])

    expected = {
        "snapshot_quantity": snapshot_qty, "actual_consumed_since_snapshot": a_served,
        "actual_unmet_since_snapshot": sum(a_unmet), "actual_expired_since_snapshot": a_waste,
        "usable_on_hand": usable, "avg_daily_demand_28d": avg, "forecast_demand_7d": f7_total,
        "days_of_inventory": usable / avg, "reorder_point": rop, "projected_waste_7d": w7,
        "projected_unmet_7d": sum(u7), "projected_waste_coverage": wc, "effective_usable": eff,
        "net_requirement": net, "recommended_order_qty": qty, "order_cost": cost, "status": status,
    }
    out = next(r for r in rows(output / "ingredient_status.csv") if r["ingredient_id"] == ing_id)
    checks = []
    for k, v in expected.items():
        got = out[k]
        # outputs are rounded to 4 decimals; allow 0.01 units (or 0.0001% of large values)
        ok = (got == v) if isinstance(v, str) else abs(float(got or 0) - v) <= TOL + 1e-6 * abs(v)
        checks.append((k, v, got, ok))

    u = ing["unit"]
    window = f"{as_of - timedelta(days=28)}..{as_of - timedelta(days=1)}"
    text = [
        f"### {ing_id} {ing['ingredient_name']} ({u})",
        "",
        f"- As-of date: {as_of} (snapshot {snap}; approved batches: {[b['batch_file'] for b in ledger] or 'none'})",
        f"- Recipe use per item: {recipe}",
        f"- Snapshot lots: {snapshot_qty:,.1f} {u}. FEFO replay of approved sales served {a_served:,.1f}, "
        f"unmet {sum(a_unmet):,.1f}, expired {a_waste:,.1f}. Usable on hand = {usable:,.1f} {u}.",
        f"- Average daily demand = sum of usage {window} / 28 = {avg * 28:,.1f} / 28 = **{avg:,.2f} {u}/day**",
        f"- Weekday index (Mon..Sun) = {[round(x, 3) for x in idx]}; 7-day forecast = **{f7_total:,.1f} {u}**",
        f"- Days of inventory = {usable:,.1f} / {avg:,.2f} = **{usable / avg:,.2f} days**",
        f"- Reorder point = {avg:,.2f} x {lead} days + safety stock {ss:,.0f} = **{rop:,.1f} {u}**",
        f"- Projected waste: next 7 days {w7:,.1f} {u}; coverage period ({cover} days) {wc:,.1f} {u}. "
        f"Effective usable = {usable:,.1f} - {wc:,.1f} = **{eff:,.1f} {u}**",
        f"- Status: {eff:,.1f} vs ROP {rop:,.1f} and ROP + 7-day forecast {rop + f7_total:,.1f} -> **{status}**",
        f"- Net requirement = unmet after arrival {sum(uc[lead:]):,.1f} + safety stock {ss:,.0f} "
        f"- stock left at end {left_end:,.1f} = {net:,.1f} {u}",
        f"- Order: {qty:,.0f} {u} (MOQ {moq:,.0f}, pack {pack:,.0f}, shelf-life cap {avg * shelf:,.0f}); "
        f"cost = {qty:,.0f} x ${float(ing['unit_cost'])} = **${cost:,.2f}**",
        "",
        "| Figure | Independent | Pipeline output | Match |", "|---|---|---|---|",
    ]
    for k, v, got, ok in checks:
        vs = v if isinstance(v, str) else f"{v:,.4f}"
        text.append(f"| {k} | {vs} | {got} | {'yes' if ok else '**NO**'} |")
    return text, checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Independently recompute ingredient figures and compare.")
    ap.add_argument("ingredients", nargs="*", default=["ING01", "ING16"])
    ap.add_argument("--clean-dir", type=Path, default=ROOT / "data" / "cleaned")
    ap.add_argument("--output-dir", type=Path, default=ROOT / "output")
    ap.add_argument("--report", type=Path, help="write the Markdown report here")
    args = ap.parse_args(argv)

    lines = ["# Independent Verification of Inventory Calculations", "",
             f"Generated {datetime.now():%Y-%m-%d %H:%M:%S}. Clean dir: `{args.clean_dir}`. "
             f"Output dir: `{args.output_dir}`.",
             "Recomputed with the Python standard library only, without the pipeline's model code.", ""]
    all_ok = True
    for i in args.ingredients:
        text, checks = verify(i, args.clean_dir, args.output_dir)
        lines += text + [""]
        bad = [c for c in checks if not c[3]]
        all_ok &= not bad
        print(f"{i}: {'PASS' if not bad else 'FAIL'} ({len(checks) - len(bad)}/{len(checks)} figures match)")
        for k, v, got, _ in bad:
            print(f"   {k}: independent {v} vs output {got}")
    lines.append(f"**Overall: {'PASS' if all_ok else 'FAIL'}**")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"report: {args.report}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
