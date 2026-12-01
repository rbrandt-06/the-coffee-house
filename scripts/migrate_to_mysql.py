"""
Migrate the local SQLite database (14 tables) to the user's ASSIGNED cloud MySQL database.

    .venv\\Scripts\\python.exe scripts/migrate_to_mysql.py inspect           # read-only look at the remote database
    .venv\\Scripts\\python.exe scripts/migrate_to_mysql.py migrate --yes     # backup + copy (approved by the user)
    .venv\\Scripts\\python.exe scripts/migrate_to_mysql.py verify            # SQLite vs MySQL vs source files

Safety:
* Credentials come from .env via scripts/cloud_config.py and are never printed; reports never show the host,
  user or database name.
* Refuses unless connected to exactly the database named in .env, over an encrypted (TLS) connection.
* Touches ONLY this project's 14 tables. Refuses if any of those names already exists as an unrelated table
  (a table whose columns differ from this project's schema). Other tables are never altered or dropped.
* The local SQLite database is backed up first (SQLite backup API) and is never modified.
* Data is copied in ONE transaction: any error rolls back and leaves the remote tables as they were.
Evidence goes to work/cloud/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import create_engine, inspect, insert, select, text
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks.verify_database import verify  # noqa: E402
from scripts.cloud_config import ConfigError, load_config, redact  # noqa: E402
from scripts.load_database import DEFAULT_SQLITE, TABLES, metadata  # noqa: E402

OUT = ROOT / "work" / "cloud"
OURS = list(TABLES)


class MigrationError(Exception):
    pass


def mysql_url(cfg) -> URL:
    return URL.create("mysql+pymysql", username=cfg.user, password=cfg.password, host=cfg.host, port=cfg.port,
                      database=cfg.database, query={"charset": "utf8mb4"})


def mysql_engine(cfg):
    return create_engine(mysql_url(cfg), pool_pre_ping=True,
                         connect_args={"connect_timeout": 15, "read_timeout": 300, "write_timeout": 300})


def sqlite_engine():
    return create_engine(f"sqlite:///file:{DEFAULT_SQLITE.as_posix()}?mode=ro&uri=true")


def check_target(engine, cfg) -> dict:
    with engine.connect() as c:
        db = c.execute(text("SELECT DATABASE()")).scalar()
        cipher = (c.execute(text("SHOW SESSION STATUS LIKE 'Ssl_cipher'")).fetchone() or ("", ""))[1]
        version = c.execute(text("SELECT VERSION()")).scalar()
    if db != cfg.database:
        raise MigrationError("connected database is not the assigned database from .env; refusing")
    if not cipher:
        raise MigrationError("connection is not encrypted (TLS); refusing")
    return {"assigned_database": True, "tls": True, "server_version": version}


def inspect_remote(engine) -> dict:
    insp = inspect(engine)
    names = sorted(insp.get_table_names())
    collisions = sorted(set(names) & set(OURS))
    mismatched = []
    for n in collisions:
        remote_cols = [c["name"] for c in insp.get_columns(n)]
        if remote_cols != [c.name for c in TABLES[n].columns]:
            mismatched.append(n)
    return {"tables_before": names, "table_count_before": len(names),
            "unrelated_tables": [n for n in names if n not in OURS],
            "project_tables_already_present": collisions, "name_collisions_with_different_schema": mismatched}


def _norm(v) -> str:
    if v is None:
        return "<NULL>"
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def table_digest(conn, table) -> tuple[int, str]:
    rows = sorted("\x1f".join(_norm(v) for v in r) for r in conn.execute(select(table)))
    return len(rows), hashlib.sha256("\x1e".join(rows).encode("utf-8")).hexdigest()


def backup_sqlite() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f"{datetime.now():%Y-%m-%d_%H%M%S}_coffee_house_sqlite_backup.db"
    with sqlite3.connect(f"file:{DEFAULT_SQLITE.as_posix()}?mode=ro", uri=True) as s, sqlite3.connect(dest) as d:
        s.backup(d)
    return dest


def migrate(cfg) -> dict:
    src, dst = sqlite_engine(), mysql_engine(cfg)
    target = check_target(dst, cfg)
    before = inspect_remote(dst)
    if before["name_collisions_with_different_schema"]:
        raise MigrationError("existing tables with project names but a different schema: "
                             f"{before['name_collisions_with_different_schema']}; refusing to overwrite")
    present = before["project_tables_already_present"]
    if present and len(present) != len(OURS):
        raise MigrationError(f"only some project tables exist remotely ({len(present)}/{len(OURS)}); refusing")
    backup = backup_sqlite()
    with src.connect() as s:
        data = {t.name: [dict(r._mapping) for r in s.execute(select(t))] for t in metadata.sorted_tables}
    t0 = time.perf_counter()
    metadata.create_all(dst, checkfirst=True)                 # creates ONLY missing project tables
    created = sorted(set(OURS) - set(present))
    try:
        with dst.begin() as conn:                             # one transaction for all data
            for t in reversed(metadata.sorted_tables):
                conn.execute(t.delete())
            for t in metadata.sorted_tables:
                rows = data[t.name]
                for i in range(0, len(rows), 2000):
                    conn.execute(insert(t), rows[i:i + 2000])
    except Exception as exc:
        raise MigrationError(f"data copy failed and was rolled back: {type(exc).__name__}: {redact(exc, cfg)}") from None
    finally:
        dst.dispose()
    after = inspect_remote(mysql_engine(cfg))
    return {"target": target, "inspection_before": before, "tables_created": created,
            "rows_copied": {k: len(v) for k, v in data.items()}, "seconds": round(time.perf_counter() - t0, 1),
            "sqlite_backup": backup.relative_to(ROOT).as_posix(), "inspection_after": after,
            "unrelated_tables_untouched": before["unrelated_tables"] == after["unrelated_tables"]}


def verify_all(cfg) -> dict:
    src, dst = sqlite_engine(), mysql_engine(cfg)
    target = check_target(dst, cfg)
    names = inspect(dst).get_table_names()
    tables = []
    with src.connect() as s, dst.connect() as m:
        for t in metadata.sorted_tables:
            sc, sh = table_digest(s, t)
            mc, mh = table_digest(m, t) if t.name in names else (None, None)
            tables.append({"table": t.name, "sqlite_rows": sc, "mysql_rows": mc, "rows_match": sc == mc,
                           "content_sha256_match": sh == mh})
        ps = dict(m.execute(select(TABLES["pipeline_status"])).all())
        ledger = [r[0] for r in m.execute(text("SELECT batch_file FROM approved_batches ORDER BY first_date"))]
        totals = m.execute(text("SELECT COUNT(*), ROUND(SUM(order_cost), 2) FROM order_recommendations")).one()
        waste = m.execute(text("SELECT ROUND(SUM(projected_waste_cost_7d), 2) FROM ingredient_status")).scalar()
        fks = m.execute(text("SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS "
                             "WHERE CONSTRAINT_SCHEMA = DATABASE()")).scalar()
    dst.dispose()
    cells = verify(mysql_url(cfg).render_as_string(hide_password=False), allow_remote=True)   # vs source CSVs
    run2 = {"latest_approved_batch": ps.get("latest_approved_batch"), "analysis_as_of_date": ps.get("analysis_as_of_date"),
            "approved_batches": ledger, "order_count": int(totals[0]), "total_order_cost": float(totals[1] or 0),
            "projected_waste_cost_7d": float(waste or 0)}
    run2_ok = (run2["latest_approved_batch"] == "new_sales_02.csv" and run2["analysis_as_of_date"] == "2026-11-30"
               and ledger == ["new_sales_01.csv", "new_sales_02.csv"] and run2["order_count"] == 12
               and abs(run2["total_order_cost"] - 1677.60) < 0.005)
    ok = (len(tables) == 14 and all(t["rows_match"] and t["content_sha256_match"] for t in tables)
          and cells["ok"] and run2_ok)
    return {"ok": ok, "target": target, "project_tables_in_mysql": sum(t["mysql_rows"] is not None for t in tables),
            "tables": tables, "foreign_key_constraints": fks,
            "cell_check_vs_source_files": {"ok": cells["ok"],
                                           "cells_compared": sum(t["cells_compared"] for t in cells["tables"]),
                                           "mismatches": sum(t["mismatches"] for t in cells["tables"]),
                                           "checks": [{k: c[k] for k in ("check", "expected", "actual", "ok")} for c in cells["checks"]]},
            "run2_confirmed": run2_ok, "run2": run2}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Migrate local SQLite to the assigned cloud MySQL database.")
    ap.add_argument("action", choices=["inspect", "migrate", "verify"])
    ap.add_argument("--yes", action="store_true", help="required for migrate (the user approved it)")
    a = ap.parse_args(argv)
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"CONFIG: {exc}")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    try:
        if a.action == "inspect":
            eng = mysql_engine(cfg)
            res = {"target": check_target(eng, cfg), **inspect_remote(eng)}
        elif a.action == "migrate":
            if not a.yes:
                print("Refusing: migrate needs --yes (the user's approval).")
                return 1
            res = migrate(cfg)
        else:
            res = verify_all(cfg)
    except MigrationError as exc:
        print(f"STOPPED: {exc}")
        return 1
    except Exception as exc:
        print(f"STOPPED: {type(exc).__name__}: {redact(exc, cfg)}")
        return 1
    path = OUT / f"{stamp}_{a.action}.json"
    text_out = redact(json.dumps(res, indent=2, default=str), cfg)       # belt and braces
    path.write_text(text_out, encoding="utf-8")
    print(text_out)
    print(f"\nsaved: {path.relative_to(ROOT)}")
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
