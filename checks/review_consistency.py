"""
Read-only consistency checks for the reviewer subagent.

Cross-checks a cleaned-data folder, an analysis output folder, and the raw-data
manifest using ONLY the Python standard library (independent of the pipeline's
pandas/model code). Prints PASS/FAIL per check; writes nothing.

    .venv\\Scripts\\python.exe checks/review_consistency.py --clean-dir data/cleaned --output-dir output

Checks: approval ledger (contiguous, hashes match the raw manifest), history is
forecasting-only, batches are deductible, no duplicate transactions, analysis
covers exactly the approved batches, stock conservation (snapshot = consumed +
expired + usable, never negative), actual consumption = approved-batch demand
only (history not deducted twice), no deliveries assumed, orders vs status vs
MOQ/pack/cost/total, expiration waste vs lots, stockouts vs status.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOL = 0.01


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def f(v) -> float:
    return float(v) if v not in ("", None) else 0.0


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL + 1e-6 * max(abs(a), abs(b))


def review(clean: Path, out: Path, manifest_path: Path) -> list[tuple[str, bool, str]]:
    res: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        res.append((name, bool(ok), detail))

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cm = json.loads((clean / "cleaning_manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((out / "analysis_summary.json").read_text(encoding="utf-8"))
    snapshot = date.fromisoformat(cm["snapshot_date"])
    ledger = sorted(rows(clean / "approved_batches.csv"), key=lambda r: r["first_date"])

    # --- approval ledger and batch sequencing ---------------------------------
    expected, problems = snapshot, []
    batches: dict[str, list[dict]] = {}
    for b in ledger:
        name = b["batch_file"]
        meta = manifest["files"].get(name, {})
        if meta.get("role") != "new_sales":
            problems.append(f"{name} is not a new_sales batch in the manifest")
        if b["sha256"] != meta.get("sha256"):
            problems.append(f"{name} hash differs from the recorded raw hash")
        if date.fromisoformat(b["first_date"]) != expected:
            problems.append(f"{name} starts {b['first_date']}, expected {expected}")
        batches[name] = rows(clean / "new_sales" / name)
        if len(batches[name]) != int(b["rows"]):
            problems.append(f"{name}: {len(batches[name])} rows in cleaned file vs {b['rows']} in ledger")
        expected = date.fromisoformat(b["last_date"]) + timedelta(days=1)
    as_of = expected
    check("approval ledger contiguous from snapshot; hashes match raw manifest", not problems,
          "; ".join(problems) or f"{len(ledger)} approved batch(es); as-of {as_of}")

    hist = rows(clean / "sales_history.csv")
    check("sales_history is forecasting-only (inventory_eligible=False, dated before snapshot)",
          all(r["inventory_eligible"] == "False" for r in hist) and max(r["sale_date"] for r in hist) < str(snapshot),
          f"{len(hist)} rows, last {max(r['sale_date'] for r in hist)}")
    batch_rows = [r for b in batches.values() for r in b]
    check("approved batch rows are deductible (inventory_eligible=True, on/after snapshot, before as-of)",
          all(r["inventory_eligible"] == "True" and str(snapshot) <= r["sale_date"] < str(as_of) for r in batch_rows),
          f"{len(batch_rows)} rows")
    ids = [r["transaction_id"] for r in hist + batch_rows]
    check("no duplicate transaction_id across history and approved batches", len(ids) == len(set(ids)),
          f"{len(ids) - len(set(ids))} duplicate(s)")

    # --- analysis describes exactly the approved data ----------------------------
    check("analysis covers exactly the approved batches",
          summary["approved_batches"] == [b["batch_file"] for b in ledger] and summary["as_of_date"] == str(as_of),
          f"analysis {summary['approved_batches']} as of {summary['as_of_date']}")
    check("no deliveries assumed", "none" in str(summary.get("assumptions", {}).get("deliveries", "")).lower(),
          str(summary.get("assumptions", {}).get("deliveries")))

    ing = {r["ingredient_id"]: r for r in rows(clean / "ingredients.csv")}
    sup = {r["ingredient_id"]: r for r in rows(clean / "suppliers.csv")}
    recipes = defaultdict(list)
    for r in rows(clean / "recipes.csv"):
        recipes[r["menu_item_id"]].append((r["ingredient_id"], f(r["quantity_per_item"])))
    status = {r["ingredient_id"]: r for r in rows(out / "ingredient_status.csv")}
    check("status covers every ingredient, all at the same as-of date",
          set(status) == set(ing) and all(r["as_of_date"] == str(as_of) for r in status.values()),
          f"{len(status)} rows")

    # --- stock conservation, no negatives, history not deducted ---------------------
    demand = defaultdict(float)
    for r in batch_rows:
        for g, q in recipes[r["menu_item_id"]]:
            demand[g] += int(r["quantity"]) * q
    cons, neg, ded = [], [], []
    for g, s in status.items():
        if not close(f(s["snapshot_quantity"]), f(s["actual_consumed_since_snapshot"]) +
                     f(s["actual_expired_since_snapshot"]) + f(s["usable_on_hand"])):
            cons.append(g)
        if f(s["usable_on_hand"]) < -TOL:
            neg.append(g)
        if not close(f(s["actual_consumed_since_snapshot"]) + f(s["actual_unmet_since_snapshot"]), demand[g]):
            ded.append(f"{g}: deducted {f(s['actual_consumed_since_snapshot']) + f(s['actual_unmet_since_snapshot']):,.1f} "
                       f"vs approved-batch demand {demand[g]:,.1f}")
    fc_neg = [r["ingredient_id"] for r in rows(out / "forecast_daily.csv")
              if f(r["usable_start"]) < -TOL or f(r["usable_end"]) < -TOL]
    check("stock conservation: snapshot = consumed + expired + usable", not cons, ", ".join(cons))
    check("physical stock never negative (status and 7-day projection)", not neg and not fc_neg,
          ", ".join(neg + fc_neg))
    check("only approved-batch sales deducted (history not deducted twice)", not ded, "; ".join(ded[:5]))

    # --- orders ---------------------------------------------------------------------
    orders = {r["ingredient_id"]: r for r in rows(out / "order_recommendations.csv")}
    order_now = {g for g, s in status.items() if s["status"] == "Order Now"}
    issues = []
    if set(orders) != order_now:
        issues.append(f"orders for {sorted(set(orders))} but Order Now = {sorted(order_now)}")
    for g, s in status.items():
        qty = f(s["recommended_order_qty"])
        if g not in order_now and qty > TOL:
            issues.append(f"{g} has quantity {qty:g} but status {s['status']}")
        if not close(f(s["order_cost"]), qty * f(ing[g]["unit_cost"])):
            issues.append(f"{g} status order_cost {s['order_cost']} != qty x unit cost")
    for g, o in orders.items():
        qty, moq, pack = f(o["order_qty"]), f(sup[g]["min_order_qty"]), f(sup[g]["pack_size"])
        if not close(qty, f(status[g]["recommended_order_qty"])):
            issues.append(f"{g} order_qty {qty:g} != status {status[g]['recommended_order_qty']}")
        if qty < moq - TOL or abs(qty / pack - round(qty / pack)) > 1e-6:
            issues.append(f"{g} qty {qty:g} violates MOQ {moq:g} / pack {pack:g}")
        if not close(f(o["order_cost"]), qty * f(ing[g]["unit_cost"])):
            issues.append(f"{g} order_cost {o['order_cost']} != {qty:g} x {ing[g]['unit_cost']}")
        if o["expected_arrival"] != str(as_of + timedelta(days=int(sup[g]["lead_time_days"]))):
            issues.append(f"{g} expected_arrival {o['expected_arrival']} != as-of + lead time")
    total = round(sum(f(o["order_cost"]) for o in orders.values()), 2)
    if not close(total, f(summary["total_order_cost"])):
        issues.append(f"order total {total} != summary {summary['total_order_cost']}")
    check("orders consistent with status, MOQ, pack size, unit cost, lead time, summary total", not issues,
          "; ".join(issues) or f"{len(orders)} order(s), total ${total:,.2f}")

    # --- expiration risk --------------------------------------------------------------
    exp = rows(out / "expiring_inventory.csv")
    waste = defaultdict(float)
    issues = []
    for r in exp:
        if r["basis"].startswith("projected"):
            waste[r["ingredient_id"]] += f(r["waste_qty"])
        if not close(f(r["waste_cost"]), f(r["waste_qty"]) * f(ing[r["ingredient_id"]]["unit_cost"])):
            issues.append(f"{r['batch_id']} waste_cost != waste_qty x unit cost")
    for g, s in status.items():
        if not close(f(s["projected_waste_7d"]), waste[g]):
            issues.append(f"{g} status projected_waste_7d {f(s['projected_waste_7d']):,.1f} != expiring lots {waste[g]:,.1f}")
        if (s["expiration_risk"] == "High") != (f(s["projected_waste_7d"]) > TOL):
            issues.append(f"{g} expiration_risk {s['expiration_risk']} inconsistent with projected waste")
    check("expiration risk and waste consistent with expiring lots", not issues, "; ".join(issues[:6]))

    # --- stockouts -------------------------------------------------------------------------
    so = rows(out / "stockouts.csv")
    unmet = defaultdict(float)
    first = {}
    for r in so:
        k = ("projected" if r["basis"].startswith("projected") else "actual", r["ingredient_id"])
        unmet[k] += f(r["unmet"])
        if k[0] == "projected":
            first[r["ingredient_id"]] = min(first.get(r["ingredient_id"], r["date"]), r["date"])
    issues = []
    for g, s in status.items():
        if not close(f(s["projected_unmet_7d"]), unmet[("projected", g)]):
            issues.append(f"{g} projected unmet {s['projected_unmet_7d']} != stockouts {unmet[('projected', g)]:,.1f}")
        if not close(f(s["actual_unmet_since_snapshot"]), unmet[("actual", g)]):
            issues.append(f"{g} actual unmet {s['actual_unmet_since_snapshot']} != stockouts {unmet[('actual', g)]:,.1f}")
        if s["projected_stockout_date"] != first.get(g, ""):
            issues.append(f"{g} projected_stockout_date {s['projected_stockout_date']!r} != first stockout {first.get(g, '')!r}")
        if f(s["projected_unmet_7d"]) > TOL and s["shortage_risk"] == "No risk":
            issues.append(f"{g} has projected unmet demand but shortage_risk 'No risk'")
    check("stockouts (actual and projected) consistent with status", not issues, "; ".join(issues[:6]))
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only consistency review of cleaned data + analysis output.")
    ap.add_argument("--clean-dir", type=Path, default=ROOT / "data" / "cleaned")
    ap.add_argument("--output-dir", type=Path, default=ROOT / "output")
    ap.add_argument("--manifest", type=Path, default=ROOT / "checks" / "raw_manifest.json")
    args = ap.parse_args(argv)
    results = review(args.clean_dir, args.output_dir, args.manifest)
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    failed = sum(not ok for _, ok, _ in results)
    print(f"\nOVERALL: {'PASS' if not failed else 'FAIL'} ({len(results) - failed}/{len(results)} checks passed)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
