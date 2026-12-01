"""
Validate raw data (read-only). Pipeline stage 1.

    .venv\\Scripts\\python.exe checks/run_checks.py                  # all files
    .venv\\Scripts\\python.exe checks/run_checks.py new_sales_01.csv # one file (cross-file checks still use all)

Writes a Markdown + JSON report to work/validation/. Exit code 1 if any
selected file FAILS, so a failed check stops the pipeline.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checks import rules as R  # noqa: E402
from checks.report import print_summary, write_reports  # noqa: E402
from checks.validate import Settings, validate_all  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate The Coffee House raw data (read-only).")
    ap.add_argument("files", nargs="*", help="raw file names to report on (default: all)")
    ap.add_argument("--no-report", action="store_true", help="print only; do not write report files")
    ap.add_argument("--clean-dir", type=Path, help="cleaned-data folder whose approved batches are used for "
                                                   "cross-file checks (default: data/cleaned)")
    args = ap.parse_args(argv)

    settings = Settings(clean_dir=args.clean_dir) if args.clean_dir else Settings()
    manifest = settings.load_manifest()
    results = validate_all(settings, only=args.files or None)
    print_summary(results)

    if not args.no_report:
        context = [
            f"Raw directory: `data/raw/` (read-only). Inventory snapshot: **{manifest['snapshot_date']}** (before opening).",
            "",
            "Snapshot rule: `sales_history.csv` is forecasting-only and must be dated before the snapshot. "
            "Sales batches must be dated on or after it; only approved batches may reduce inventory.",
        ]
        md, js = write_reports(results, R.REPORT_DIR, "validation", "Raw Data Validation Report", context)
        print(f"\nreport: {md.relative_to(R.ROOT)}\n        {js.relative_to(R.ROOT)}")

    failed = [r.file for r in results.values() if r.status == "FAIL"]
    print("\nOVERALL:", "FAIL (" + ", ".join(failed) + ")" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
