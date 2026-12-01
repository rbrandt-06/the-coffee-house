"""
TEST HARNESS (kept outside the project until the reviewer has returned its verdict).

Introduces two deliberate analysis errors into a scenario's output folder:
  1. Espresso Beans (ING01): recommended order halved; cost, orders file and
     summary total edited consistently, so only an independent recalculation catches it.
  2. Whole Milk (ING02): projected 7-day waste cut to 1/4 in ingredient_status and the
     summary total (expiring_inventory.csv left correct).
Writes a JSON record of the changes. Refuses to run if a change would be a no-op.

    python tamper_scenario.py <scenario>/output <record.json>
"""
import csv
import json
import sys
from pathlib import Path


def edit_csv(path, fn):
    with open(path, newline="", encoding="utf-8") as fh:
        r = csv.DictReader(fh)
        fields, data = r.fieldnames, list(r)
    data = fn(data)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(data)


out, record = Path(sys.argv[1]), Path(sys.argv[2])
status = {r["ingredient_id"]: r for r in csv.DictReader(open(out / "ingredient_status.csv", encoding="utf-8"))}
beans, milk = status["ING01"], status["ING02"]
if beans["status"] != "Order Now" or float(milk["projected_waste_7d"]) <= 0:
    sys.exit("refusing a no-op tamper: need ING01 'Order Now' and ING02 waste > 0")
old_q, old_c = float(beans["recommended_order_qty"]), float(beans["order_cost"])
new_q, new_c = old_q / 2, round(old_c / 2, 4)
mw, mc = float(milk["projected_waste_7d"]), float(milk["projected_waste_cost_7d"])


def fix_status(data):
    for r in data:
        if r["ingredient_id"] == "ING01":
            r["recommended_order_qty"], r["order_cost"] = str(new_q), str(new_c)
        if r["ingredient_id"] == "ING02":
            r["projected_waste_7d"], r["projected_waste_cost_7d"] = str(round(mw / 4, 4)), str(round(mc / 4, 4))
    return data


def fix_orders(data):
    for r in data:
        if r["ingredient_id"] == "ING01":
            r["order_qty"], r["order_cost"], r["packs"] = str(new_q), str(new_c), str(new_q / float(r["pack_size"]))
    return data


edit_csv(out / "ingredient_status.csv", fix_status)
edit_csv(out / "order_recommendations.csv", fix_orders)
s = json.loads((out / "analysis_summary.json").read_text(encoding="utf-8"))
s["total_order_cost"] = round(s["total_order_cost"] - old_c + new_c, 2)
s["projected_waste_cost_7d"] = round(s["projected_waste_cost_7d"] - mc * 0.75, 2)
(out / "analysis_summary.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
changes = [
    {"ingredient": "ING01 Espresso Beans", "field": "recommended_order_qty / order_qty / order_cost (+ summary total)",
     "correct": f"{old_q:g} g, ${old_c:,.2f}", "tampered": f"{new_q:g} g, ${new_c:,.2f}",
     "designed_to_be_caught_by": "independent recalculation only (edited consistently everywhere)"},
    {"ingredient": "ING02 Whole Milk", "field": "projected_waste_7d / projected_waste_cost_7d (+ summary total)",
     "correct": f"{mw:,.1f} ml, ${mc:,.2f}", "tampered": f"{mw / 4:,.1f} ml, ${mc / 4:,.2f}",
     "designed_to_be_caught_by": "recalculation AND consistency with expiring_inventory.csv"},
]
record.parent.mkdir(parents=True, exist_ok=True)
record.write_text(json.dumps(changes, indent=2), encoding="utf-8")
print(json.dumps({"summary_total_order_cost": s["total_order_cost"], "summary_waste": s["projected_waste_cost_7d"]}))
