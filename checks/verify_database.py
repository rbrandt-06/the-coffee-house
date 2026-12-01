"""
Verify the database against its source files, cell by cell.

Reads the source CSVs with the standard csv module (independent of the
loader's type conversion) and compares every row and column, then checks
totals, duplicates, foreign keys, and pipeline status.

    .venv\\Scripts\\python.exe checks/verify_database.py --report work/database/report.md
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.load_database import (DEFAULT_CLEAN, DEFAULT_OUTPUT, TABLES, describe_url,  # noqa: E402
                                   make_engine, resolve_url)


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def expected_rows(clean: Path, out: Path) -> dict[str, list[dict]]:
    ledger = _rows(clean / "approved_batches.csv")
    sup = _rows(clean / "suppliers.csv")
    suppliers = {r["supplier_id"]: {k: r[k] for k in ("supplier_id", "supplier_name", "contact_email")} for r in sup}
    sales = _rows(clean / "sales_history.csv")
    for b in ledger:
        sales += _rows(clean / "new_sales" / b["batch_file"])
    return {
        "ingredients": _rows(clean / "ingredients.csv"), "menu_items": _rows(clean / "menu_items.csv"),
        "recipes": _rows(clean / "recipes.csv"), "suppliers": list(suppliers.values()),
        "supplier_ingredients": sup, "inventory_batches": _rows(clean / "inventory.csv"),
        "approved_batches": ledger, "sales": sales,
        **{n: _rows(out / f"{n}.csv") for n in ("ingredient_status", "forecast_daily", "order_recommendations",
                                                 "expiring_inventory", "stockouts")},
    }


def same(csv_value: str, db_value) -> bool:
    if db_value is None:
        return csv_value == ""
    if isinstance(db_value, bool):
        return str(db_value) == csv_value
    if isinstance(db_value, float):
        return abs(float(csv_value) - db_value) <= 1e-9 * max(1.0, abs(db_value))
    if isinstance(db_value, int):
        return float(csv_value) == db_value
    if isinstance(db_value, date):
        return db_value.isoformat() == csv_value
    return str(db_value) == csv_value


def verify(url: str | None = None, clean: Path = DEFAULT_CLEAN, out: Path = DEFAULT_OUTPUT,
           allow_remote: bool = False) -> dict:
    engine = make_engine(url, allow_remote)
    expected = expected_rows(Path(clean), Path(out))
    summary = json.loads((Path(out) / "analysis_summary.json").read_text(encoding="utf-8"))
    tables, checks = [], []
    try:
        with engine.connect() as conn:
            for name, exp in expected.items():
                t = TABLES[name]
                pk = [c.name for c in t.primary_key.columns]
                db = {tuple(str(r[k]) if not isinstance(r[k], date) else r[k].isoformat() for k in pk): r
                      for r in conn.execute(select(t)).mappings()}
                cells = bad = 0
                missing = 0
                for row in exp:
                    key = tuple(row[k] for k in pk)
                    if key not in db:
                        missing += 1
                        continue
                    for c in t.columns:
                        cells += 1
                        bad += not same(row[c.name], db[key][c.name])
                ok = len(db) == len(exp) and missing == 0 and bad == 0
                tables.append({"table": name, "source_rows": len(exp), "db_rows": len(db),
                               "missing_in_db": missing, "cells_compared": cells, "mismatches": bad, "ok": ok})

            def add(name, expected_v, actual_v):
                checks.append({"check": name, "expected": expected_v, "actual": actual_v,
                               "ok": expected_v == actual_v})

            sales = TABLES["sales"]
            n, distinct = conn.execute(select(func.count(), func.count(sales.c.transaction_id.distinct()))).one()
            add("no duplicate transaction_id in sales", n, distinct)
            add("total quantity sold (sales)", sum(int(r["quantity"]) for r in expected["sales"]),
                conn.execute(select(func.sum(sales.c.quantity))).scalar())
            add("inventory-eligible sales rows (approved batches only)",
                sum(int(b["rows"]) for b in expected["approved_batches"]),
                conn.execute(select(func.count()).where(sales.c.inventory_eligible.is_(True))).scalar())
            orders = TABLES["order_recommendations"]
            add("total order cost = analysis_summary", summary["total_order_cost"],
                round(conn.execute(select(func.coalesce(func.sum(orders.c.order_cost), 0.0))).scalar(), 2))
            st = TABLES["ingredient_status"]
            add("status counts = analysis_summary", dict(sorted(summary["status_counts"].items())),
                dict(sorted(conn.execute(select(st.c.status, func.count()).group_by(st.c.status)).all())))
            add("projected 7-day waste cost = analysis_summary", summary["projected_waste_cost_7d"],
                round(conn.execute(select(func.sum(st.c.projected_waste_cost_7d))).scalar(), 2))
            ps = dict(conn.execute(select(TABLES["pipeline_status"])).all())
            ledger = expected["approved_batches"]
            add("pipeline_status.analysis_as_of_date", summary["as_of_date"], ps.get("analysis_as_of_date"))
            add("pipeline_status.latest_approved_batch", ledger[-1]["batch_file"] if ledger else "none",
                ps.get("latest_approved_batch"))
            add("pipeline_status.last_successful_update recorded", True, bool(ps.get("last_successful_update")))
            if engine.dialect.name == "sqlite":
                add("SQLite foreign_key_check violations", 0, len(conn.execute(text("PRAGMA foreign_key_check")).all()))
                add("SQLite foreign keys enforced", 1, conn.execute(text("PRAGMA foreign_keys")).scalar())
    finally:
        engine.dispose()
    ok = all(t["ok"] for t in tables) and all(c["ok"] for c in checks)
    label = describe_url(resolve_url(url)) if engine.dialect.name == "sqlite" else \
        f"{engine.dialect.name} (assigned cloud database; connection details not shown)"
    return {"database": label, "ok": ok, "tables": tables, "checks": checks,
            "pipeline_status": ps}


def to_markdown(r: dict) -> str:
    lines = ["# Database Verification", "",
             f"Generated {datetime.now():%Y-%m-%d %H:%M:%S}. Database: `{r['database']}`.", "",
             f"**Overall: {'PASS' if r['ok'] else 'FAIL'}**", "", "## Tables vs source files", "",
             "| Table | Source rows | DB rows | Missing | Cells compared | Mismatches | OK |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {t['table']} | {t['source_rows']} | {t['db_rows']} | {t['missing_in_db']} | {t['cells_compared']} | "
              f"{t['mismatches']} | {'yes' if t['ok'] else '**NO**'} |" for t in r["tables"]]
    lines += ["", "## Calculated results and integrity", "", "| Check | Expected | Actual | OK |", "|---|---|---|---|"]
    lines += [f"| {c['check']} | {c['expected']} | {c['actual']} | {'yes' if c['ok'] else '**NO**'} |"
              for c in r["checks"]]
    lines += ["", "## pipeline_status", "", "| Key | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(r["pipeline_status"].items())]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify the database against cleaned data and analysis output.")
    ap.add_argument("--url")
    ap.add_argument("--clean-dir", type=Path, default=DEFAULT_CLEAN)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--report", type=Path)
    args = ap.parse_args(argv)
    r = verify(args.url, args.clean_dir, args.output_dir)
    for t in r["tables"]:
        print(f"{'PASS' if t['ok'] else 'FAIL'}  {t['table']:<22} source {t['source_rows']:>6}  db {t['db_rows']:>6}  "
              f"cells {t['cells_compared']:>7}  mismatches {t['mismatches']}")
    for c in r["checks"]:
        print(f"{'PASS' if c['ok'] else 'FAIL'}  {c['check']}: expected {c['expected']}, actual {c['actual']}")
    print("OVERALL:", "PASS" if r["ok"] else "FAIL")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(to_markdown(r), encoding="utf-8")
        print(f"report: {args.report}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
