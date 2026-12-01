"""
Pipeline stage 2: clean validated raw data into data/cleaned/.

    # Reference data + sales history (forecasting only)
    .venv\\Scripts\\python.exe scripts/clean_data.py

    # Approve one new-sales batch (one batch per workflow run, in date order)
    .venv\\Scripts\\python.exe scripts/clean_data.py --batch new_sales_01.csv
    .venv\\Scripts\\python.exe scripts/clean_data.py --batch new_sales_01.csv --dry-run

Rules:
* Raw files are never modified. Every input is re-validated first
  (checks/validate.py, including the SHA-256 tamper check).
* A file with ANY validation error is rejected as a whole. Nothing is
  corrected, dropped, or written to data/cleaned/; a rejection report goes
  to work/validation/.
* Snapshot rule: sales_history -> inventory_eligible = False (forecasting only).
  Approved batches -> inventory_eligible = True. Batches must be approved in
  date order starting on the snapshot date, with no overlap or gap.
* Approved batches are written once (exclusive create) and recorded in
  data/cleaned/approved_batches.csv. They are never overwritten.
* No assumption is made that recommended orders were delivered.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checks import rules as R  # noqa: E402
from checks.report import print_summary, write_reports  # noqa: E402
from checks.validate import (  # noqa: E402
    BATCH_SUBDIR, ERROR, LEDGER_COLUMNS, LEDGER_NAME, NUMERIC_KINDS, Issue, Settings,
    load_ledger, parse_date, read_csv_untrusted, sha256_file, validate_all,
)

CLEANING_MANIFEST = "cleaning_manifest.json"


class CleaningError(Exception):
    pass


def _typed(df: pd.DataFrame, schema: dict) -> pd.DataFrame:
    """Convert validated text columns to numbers. Dates stay ISO strings."""
    out = df.copy()
    for col, kind in schema.items():
        if kind in NUMERIC_KINDS:
            out[col] = pd.to_numeric(out[col])
            if kind == "posint":
                out[col] = out[col].astype("int64")
    return out


def _clean_sales(df: pd.DataFrame, source: str, eligible: bool) -> pd.DataFrame:
    out = _typed(df, R.SCHEMAS["sales"])
    out["inventory_eligible"] = eligible
    out["source_file"] = source
    return out.sort_values(["sale_date", "transaction_id"], kind="stable").reset_index(drop=True)


def _atomic_write(clean_dir: Path, frames: dict[str, pd.DataFrame], extra: dict[str, str]) -> None:
    """Write everything to a staging folder first, then move into place."""
    staging = clean_dir / ".staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for name, df in frames.items():
        with open(staging / name, "w", newline="", encoding="utf-8") as fh:
            df.to_csv(fh, index=False)
    for name, text in extra.items():
        (staging / name).write_text(text, encoding="utf-8")
    for p in staging.iterdir():
        os.replace(p, clean_dir / p.name)
    staging.rmdir()


def _reject(results: dict, settings: Settings, stem: str, title: str, reason: str) -> Path:
    md, _ = write_reports(results, settings.report_dir, stem, title,
                          [f"**Rejected.** {reason}", "",
                           "Nothing was written to `data/cleaned/`. Raw files were not modified."])
    return md


# ---------------------------------------------------------------------------
def clean_reference(settings: Settings | None = None) -> dict:
    """Validate and clean the reference files and sales history."""
    settings = settings or Settings()
    manifest = settings.load_manifest()
    roles = {n: m["role"] for n, m in manifest["files"].items()}
    needed = [n for n in roles if roles[n] in (R.ROLE_REFERENCE, R.ROLE_HISTORY)]

    results = validate_all(settings)
    failed = [n for n in needed if results[n].status == "FAIL"]
    if failed:
        md = _reject({n: results[n] for n in needed}, settings, "cleaning_rejected",
                     "Cleaning Rejected", f"Failed validation: {', '.join(failed)}.")
        raise CleaningError(f"validation failed for {', '.join(failed)}; nothing written. Report: {md}")

    outputs, record = {}, {}
    for n in needed:
        raw = read_csv_untrusted(Path(settings.raw_dir) / n)
        if roles[n] == R.ROLE_HISTORY:
            clean = _clean_sales(raw, n, eligible=False)
        else:
            clean = _typed(raw, R.SCHEMAS[n])
        if len(clean) != len(raw):
            raise CleaningError(f"row count changed while cleaning {n}")
        outputs[n] = clean
        record[n] = {"source_sha256": sha256_file(Path(settings.raw_dir) / n), "role": roles[n],
                     "rows_in": len(raw), "rows_out": len(clean)}

    cm = {
        "cleaned_at": datetime.now().isoformat(timespec="seconds"),
        "snapshot_date": manifest["snapshot_date"],
        "snapshot_rule": ("inventory.csv is counted before opening on snapshot_date and already reflects "
                          "sales_history. sales_history rows have inventory_eligible=False (forecasting only). "
                          "Only approved batches in new_sales/ (inventory_eligible=True, sale_date >= "
                          "snapshot_date) may reduce inventory."),
        "deliveries": "None recorded. Recommended orders are NOT assumed delivered.",
        "files": record,
    }
    Path(settings.clean_dir).mkdir(parents=True, exist_ok=True)
    _atomic_write(Path(settings.clean_dir), outputs, {CLEANING_MANIFEST: json.dumps(cm, indent=2)})
    return {"status": "CLEANED", "files": record}


# ---------------------------------------------------------------------------
def promote_batch(name: str, settings: Settings | None = None, dry_run: bool = False) -> dict:
    """Validate one new-sales batch and, if it passes, approve it into data/cleaned/new_sales/."""
    settings = settings or Settings()
    manifest = settings.load_manifest()
    role = manifest["files"].get(name, {}).get("role")
    if role not in R.BATCH_ROLES:
        raise CleaningError(f"{name} is not a sales batch listed in checks/raw_manifest.json")
    clean_dir = Path(settings.clean_dir)
    if not (clean_dir / CLEANING_MANIFEST).exists():
        raise CleaningError("cleaned reference data not found; run scripts/clean_data.py (no arguments) first")

    raw_path = Path(settings.raw_dir) / name
    ledger = load_ledger(settings)
    if raw_path.exists() and name in set(ledger["batch_file"]):
        row = ledger[ledger["batch_file"] == name].iloc[0]
        if row["sha256"] == sha256_file(raw_path):
            return {"status": "ALREADY_APPROVED", "batch": name, "rows": int(row["rows"])}
        raise CleaningError(f"{name} was approved earlier with different content; refusing to replace it")

    results = validate_all(settings)
    res = results[name]
    blocking = {n: results[n] for n in R.REFERENCE_FILES if results[n].status == "FAIL"}

    # Sequence rule: the batch must start on the next day not yet covered
    snapshot = date.fromisoformat(manifest["snapshot_date"])
    expected = snapshot
    if len(ledger):
        expected = max(date.fromisoformat(d) for d in ledger["last_date"]) + timedelta(days=1)
    dates: list[date] = []
    if raw_path.exists() and res.rows is not None:
        raw_df = read_csv_untrusted(raw_path)
        if "sale_date" in raw_df.columns:
            dates = sorted({d for d in (parse_date(v) for v in raw_df["sale_date"]) if d})
    if not dates:
        res.issues.append(Issue(name, "BATCH_SEQUENCE", ERROR, "batch contains no valid sale dates"))
    elif dates[0] != expected:
        why = (f"sales from {expected} to {dates[0] - timedelta(days=1)} have not been approved yet, "
               "so inventory would skip those days") if dates[0] > expected else \
              f"it starts before {expected}, which is already covered by the snapshot or an approved batch"
        res.issues.append(Issue(name, "BATCH_SEQUENCE", ERROR,
                                f"batch starts on {dates[0]} but the next unapproved day is {expected}; {why}"))

    if role == R.ROLE_TEST and res.status == "PASS":
        res.issues.append(Issue(name, "BATCH_SEQUENCE", ERROR, "test batches are never approved"))

    if res.status == "FAIL" or blocking:
        reason = (f"`{name}` failed validation with {len(res.errors)} error(s)."
                  + (f" Reference files failing: {', '.join(blocking)}." if blocking else ""))
        md = _reject({name: res, **blocking}, settings, f"rejected_{Path(name).stem}",
                     f"Batch Rejected: {name}", reason)
        return {"status": "REJECTED", "batch": name, "errors": len(res.errors), "report": md, "result": res}

    if dry_run:
        return {"status": "WOULD_APPROVE", "batch": name, "rows": res.rows,
                "first_date": dates[0].isoformat(), "last_date": dates[-1].isoformat()}

    clean = _clean_sales(read_csv_untrusted(raw_path), name, eligible=True)
    (clean_dir / BATCH_SUBDIR).mkdir(parents=True, exist_ok=True)
    with open(clean_dir / BATCH_SUBDIR / name, "x", newline="", encoding="utf-8") as fh:  # never overwrite
        clean.to_csv(fh, index=False)
    entry = {"batch_file": name, "sha256": sha256_file(raw_path), "rows": len(clean),
             "first_date": dates[0].isoformat(), "last_date": dates[-1].isoformat(),
             "approved_at": datetime.now().isoformat(timespec="seconds")}
    new_ledger = pd.concat([ledger, pd.DataFrame([entry])], ignore_index=True)[LEDGER_COLUMNS]
    tmp = clean_dir / (LEDGER_NAME + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        new_ledger.to_csv(fh, index=False)
    os.replace(tmp, clean_dir / LEDGER_NAME)
    return {"status": "APPROVED", **entry}


# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clean validated raw data into data/cleaned/.")
    ap.add_argument("--batch", help="approve one new-sales batch, e.g. new_sales_01.csv")
    ap.add_argument("--dry-run", action="store_true", help="validate the batch but write nothing")
    args = ap.parse_args(argv)
    try:
        if args.batch:
            out = promote_batch(args.batch, dry_run=args.dry_run)
            if out["status"] == "REJECTED":
                print_summary({args.batch: out["result"]})
                print(f"\nREJECTED: {args.batch} ({out['errors']} errors). Nothing written to data/cleaned/.")
                print(f"report: {Path(out['report']).relative_to(R.ROOT)}")
                return 1
            print({k: v for k, v in out.items() if k != "result"})
        else:
            out = clean_reference()
            print("CLEANED -> data/cleaned/")
            for n, rec in out["files"].items():
                print(f"  {n:<20} {rec['role']:<10} rows in {rec['rows_in']:>6}  rows out {rec['rows_out']:>6}")
        return 0
    except CleaningError as exc:
        print(f"CLEANING STOPPED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
