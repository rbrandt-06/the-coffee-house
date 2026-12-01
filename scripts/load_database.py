"""
Pipeline stage: load cleaned data + analysis results into the database.

    .venv\\Scripts\\python.exe scripts/load_database.py
    .venv\\Scripts\\python.exe scripts/load_database.py --clean-dir <dir> --output-dir <dir> --url sqlite:///<file>

* SQLAlchemy Core with portable types (String(n), Double, Date, Boolean), so the
  same code runs on MySQL by changing only the connection URL.
* Connection URL: --url, else env var COFFEE_DB_URL, else output/coffee_house.db.
  Phase 1 (local) refuses any non-SQLite URL unless --allow-remote is given;
  that flag is for Phase 2 and requires the user's approval.
* Full refresh inside ONE transaction: delete all rows, insert all rows. Any
  error (duplicate key, broken foreign key, bad value) rolls everything back, so
  the previous valid database state is kept.
* Only cleaned data (data/cleaned) and analysis output (output/) are loaded.
  Sales = sales_history + batches in approved_batches.csv; unapproved raw
  batches are never loaded. The analysis must match the approved batches.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import (Boolean, Column, Date, Double, ForeignKey, Integer, MetaData, String, Table, Text,
                        create_engine, event, insert)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CLEAN = ROOT / "data" / "cleaned"
DEFAULT_OUTPUT = ROOT / "output"
DEFAULT_SQLITE = ROOT / "output" / "coffee_house.db"
ENV_VAR = "COFFEE_DB_URL"


class LoadError(Exception):
    pass


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_conn, _record):
    if isinstance(dbapi_conn, sqlite3.Connection):     # SQLite enforces FKs only when asked
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
metadata = MetaData()
S = String(20)


def ing_fk(pk: bool = False) -> Column:
    return Column("ingredient_id", S, ForeignKey("ingredients.ingredient_id"), primary_key=pk, nullable=False)


Table("ingredients", metadata,
      Column("ingredient_id", S, primary_key=True), Column("ingredient_name", String(100), nullable=False),
      Column("unit", String(10), nullable=False), Column("unit_cost", Double, nullable=False),
      Column("shelf_life_days", Integer, nullable=False), Column("safety_stock", Double, nullable=False))
Table("menu_items", metadata,
      Column("menu_item_id", S, primary_key=True), Column("item_name", String(100), nullable=False),
      Column("category", String(20), nullable=False), Column("price", Double, nullable=False))
Table("recipes", metadata,
      Column("menu_item_id", S, ForeignKey("menu_items.menu_item_id"), primary_key=True), ing_fk(pk=True),
      Column("quantity_per_item", Double, nullable=False), Column("unit", String(10), nullable=False))
Table("suppliers", metadata,
      Column("supplier_id", S, primary_key=True), Column("supplier_name", String(100), nullable=False),
      Column("contact_email", String(200), nullable=False))
Table("supplier_ingredients", metadata,
      ing_fk(pk=True), Column("supplier_id", S, ForeignKey("suppliers.supplier_id"), nullable=False),
      Column("lead_time_days", Integer, nullable=False), Column("min_order_qty", Double, nullable=False),
      Column("pack_size", Double, nullable=False), Column("unit", String(10), nullable=False))
Table("inventory_batches", metadata,
      Column("batch_id", String(40), primary_key=True), ing_fk(),
      Column("quantity_on_hand", Double, nullable=False), Column("unit", String(10), nullable=False),
      Column("received_date", Date, nullable=False), Column("expiration_date", Date, nullable=False),
      Column("snapshot_date", Date, nullable=False))
Table("approved_batches", metadata,
      Column("batch_file", String(100), primary_key=True), Column("sha256", String(64), nullable=False),
      Column("rows", Integer, nullable=False), Column("first_date", Date, nullable=False),
      Column("last_date", Date, nullable=False), Column("approved_at", String(32), nullable=False))
Table("sales", metadata,     # transaction_id primary key = no duplicate transactions
      Column("transaction_id", String(30), primary_key=True), Column("sale_date", Date, nullable=False, index=True),
      Column("menu_item_id", S, ForeignKey("menu_items.menu_item_id"), nullable=False),
      Column("quantity", Integer, nullable=False), Column("notes", Text),
      Column("inventory_eligible", Boolean, nullable=False), Column("source_file", String(100), nullable=False))
Table("ingredient_status", metadata,
      ing_fk(pk=True), Column("ingredient_name", String(100)), Column("unit", String(10)),
      Column("as_of_date", Date, nullable=False), Column("status", String(20), nullable=False),
      Column("shortage_risk", String(20), nullable=False), Column("expiration_risk", String(20), nullable=False),
      *[Column(c, Double) for c in (
          "snapshot_quantity", "actual_consumed_since_snapshot", "actual_unmet_since_snapshot",
          "actual_expired_since_snapshot", "actual_waste_cost_since_snapshot", "usable_on_hand",
          "avg_daily_demand_28d", "forecast_demand_7d", "days_of_inventory", "projected_waste_7d",
          "projected_waste_cost_7d", "projected_unmet_7d")],
      Column("projected_stockout_date", Date), Column("lead_time_days", Integer),
      *[Column(c, Double) for c in ("safety_stock", "reorder_point")], Column("coverage_days", Integer),
      *[Column(c, Double) for c in (
          "projected_waste_coverage", "effective_usable", "effective_days_of_inventory",
          "unmet_before_arrival", "net_requirement", "recommended_order_qty", "order_cost")],
      Column("supplier_id", S, ForeignKey("suppliers.supplier_id")), Column("notes", Text))
Table("forecast_daily", metadata,
      ing_fk(pk=True), Column("ingredient_name", String(100)), Column("unit", String(10)),
      Column("date", Date, primary_key=True), Column("weekday", String(3)),
      *[Column(c, Double) for c in ("forecast_demand", "usable_start", "consumed", "expired", "unmet",
                                    "usable_end")])
Table("order_recommendations", metadata,
      ing_fk(pk=True), Column("ingredient_name", String(100)),
      Column("supplier_id", S, ForeignKey("suppliers.supplier_id"), nullable=False),
      Column("supplier_name", String(100)), Column("order_date", Date, nullable=False),
      Column("expected_arrival", Date, nullable=False), Column("order_qty", Double, nullable=False),
      Column("unit", String(10)), Column("pack_size", Double), Column("packs", Double),
      Column("unit_cost", Double), Column("order_cost", Double, nullable=False),
      Column("reason", Text), Column("notes", Text))
Table("expiring_inventory", metadata,
      Column("basis", String(40), primary_key=True),
      ing_fk(), Column("ingredient_name", String(100)),
      Column("batch_id", String(40), ForeignKey("inventory_batches.batch_id"), primary_key=True),
      Column("unit", String(10)), Column("expiration_date", Date), Column("days_until_expiry", Integer),
      *[Column(c, Double) for c in ("quantity_at_as_of", "used_before_expiry", "waste_qty", "waste_cost")])
Table("stockouts", metadata,
      Column("basis", String(40), primary_key=True), Column("date", Date, primary_key=True), ing_fk(pk=True),
      Column("ingredient_name", String(100)), Column("unit", String(10)),
      *[Column(c, Double) for c in ("demand", "served", "unmet")])
Table("pipeline_status", metadata,
      Column("key", String(50), primary_key=True), Column("value", String(255), nullable=False))

TABLES = metadata.tables


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------
def resolve_url(url: str | None = None) -> str:
    return url or os.environ.get(ENV_VAR) or f"sqlite:///{DEFAULT_SQLITE.as_posix()}"


def describe_url(url: str) -> str:
    """Safe to print: password hidden."""
    return make_url(url).render_as_string(hide_password=True)


def make_engine(url: str | None = None, allow_remote: bool = False) -> Engine:
    url = resolve_url(url)
    if make_url(url).get_backend_name() != "sqlite" and not allow_remote:
        raise LoadError("Phase 1 is local only: refusing a non-SQLite database URL "
                        "(use --allow-remote only after the user approves Phase 2)")
    return create_engine(url)


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
def _csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise LoadError(f"missing input file: {path}")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def source_frames(clean_dir: Path, output_dir: Path) -> tuple[dict[str, pd.DataFrame], dict]:
    c, o = Path(clean_dir), Path(output_dir)
    ledger_path = c / "approved_batches.csv"
    ledger = _csv(ledger_path) if ledger_path.exists() else pd.DataFrame(
        columns=["batch_file", "sha256", "rows", "first_date", "last_date", "approved_at"])
    sup = _csv(c / "suppliers.csv")
    frames = {
        "ingredients": _csv(c / "ingredients.csv"),
        "menu_items": _csv(c / "menu_items.csv"),
        "recipes": _csv(c / "recipes.csv"),
        "suppliers": sup[["supplier_id", "supplier_name", "contact_email"]].drop_duplicates(),
        "supplier_ingredients": sup[["ingredient_id", "supplier_id", "lead_time_days", "min_order_qty",
                                     "pack_size", "unit"]],
        "inventory_batches": _csv(c / "inventory.csv"),
        "approved_batches": ledger,
        "sales": pd.concat([_csv(c / "sales_history.csv")] +
                           [_csv(c / "new_sales" / f) for f in ledger["batch_file"]], ignore_index=True),
        "ingredient_status": _csv(o / "ingredient_status.csv"),
        "forecast_daily": _csv(o / "forecast_daily.csv"),
        "order_recommendations": _csv(o / "order_recommendations.csv"),
        "expiring_inventory": _csv(o / "expiring_inventory.csv"),
        "stockouts": _csv(o / "stockouts.csv"),
    }

    # The analysis must describe exactly the approved data being loaded.
    cm = json.loads((c / "cleaning_manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((o / "analysis_summary.json").read_text(encoding="utf-8"))
    batches = ledger["batch_file"].tolist()
    expected_as_of = (date.fromisoformat(ledger["last_date"].max()) + timedelta(days=1)).isoformat() \
        if batches else cm["snapshot_date"]
    if summary["approved_batches"] != batches or summary["as_of_date"] != expected_as_of:
        raise LoadError(f"analysis results are out of date: analysis covers {summary['approved_batches']} "
                        f"(as of {summary['as_of_date']}), approved batches are {batches} "
                        f"(as of {expected_as_of}). Re-run scripts/analyze_inventory.py first.")
    status = {
        "snapshot_date": cm["snapshot_date"],
        "cleaned_at": cm["cleaned_at"],
        "approved_batch_count": str(len(batches)),
        "latest_approved_batch": batches[-1] if batches else "none",
        "analysis_as_of_date": summary["as_of_date"],
        "analysis_generated_at": summary["generated_at"],
        "order_count": str(summary["order_count"]),
        "total_order_cost": str(summary["total_order_cost"]),
    }
    return frames, status


def to_records(table: Table, df: pd.DataFrame) -> list[dict]:
    cols = [c.name for c in table.columns]
    missing, extra = set(cols) - set(df.columns), set(df.columns) - set(cols)
    if missing or extra:
        raise LoadError(f"{table.name}: columns do not match the schema (missing {sorted(missing)}, "
                        f"unexpected {sorted(extra)})")
    out = []
    for row in df[cols].itertuples(index=False):
        rec = {}
        for col, v in zip(table.columns, row):
            t = col.type
            try:
                if isinstance(t, Boolean):
                    rec[col.name] = {"True": True, "False": False}[v]
                elif v == "" and not isinstance(t, (String, Text)):
                    rec[col.name] = None
                elif isinstance(t, Date):
                    rec[col.name] = date.fromisoformat(v)
                elif isinstance(t, Integer):
                    f = float(v)
                    if not f.is_integer():
                        raise ValueError("not a whole number")
                    rec[col.name] = int(f)
                elif isinstance(t, Double):
                    rec[col.name] = float(v)
                else:
                    rec[col.name] = v
            except (ValueError, KeyError) as exc:
                raise LoadError(f"{table.name}.{col.name}: cannot store value '{str(v)[:40]}' ({exc})") from exc
        out.append(rec)
    return out


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------
def load_database(clean_dir: Path = DEFAULT_CLEAN, output_dir: Path = DEFAULT_OUTPUT,
                  url: str | None = None, allow_remote: bool = False) -> dict:
    engine = make_engine(url, allow_remote)
    frames, status = source_frames(clean_dir, output_dir)
    records = {name: to_records(TABLES[name], df) for name, df in frames.items()}
    status["last_successful_update"] = datetime.now().isoformat(timespec="seconds")
    records["pipeline_status"] = [{"key": k, "value": v} for k, v in status.items()]

    try:
        metadata.create_all(engine)
        with engine.begin() as conn:                          # one transaction: all or nothing
            for t in reversed(metadata.sorted_tables):
                conn.execute(t.delete())
            for t in metadata.sorted_tables:
                if records[t.name]:
                    conn.execute(insert(t), records[t.name])
    except SQLAlchemyError as exc:
        msg = str(exc.orig) if getattr(exc, "orig", None) else type(exc).__name__
        raise LoadError(f"database update failed and was rolled back; previous data kept ({msg})") from exc
    finally:
        engine.dispose()
    return {"database": describe_url(resolve_url(url)), "rows": {k: len(v) for k, v in records.items()},
            "status": status}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Load cleaned data and analysis results into the database.")
    ap.add_argument("--clean-dir", type=Path, default=DEFAULT_CLEAN)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--url", help=f"SQLAlchemy URL (default: ${ENV_VAR} or output/coffee_house.db)")
    ap.add_argument("--allow-remote", action="store_true", help="Phase 2 only, after user approval")
    args = ap.parse_args(argv)
    try:
        out = load_database(args.clean_dir, args.output_dir, args.url, args.allow_remote)
    except LoadError as exc:
        print(f"LOAD STOPPED: {exc}")
        return 1
    print(f"loaded into {out['database']}")
    for k, v in out["rows"].items():
        print(f"  {k:<22} {v:>6} rows")
    for k, v in out["status"].items():
        print(f"  status.{k} = {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
