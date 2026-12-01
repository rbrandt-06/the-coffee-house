"""
Build an ISOLATED scenario for testing the reviewer subagent.

Copies data/cleaned to <dest>/cleaned, approves the given batches THERE ONLY,
runs the analysis into <dest>/output, and loads <dest>/coffee_house.db.
The real data/cleaned, output/ and database are never touched.

    .venv\\Scripts\\python.exe checks/make_review_scenario.py <dest> --batches new_sales_01.csv

Use --no-db to stop after the analysis, so a test harness can alter the outputs
before loading them with scripts/load_database.py (--clean-dir/--output-dir/--url).
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks import rules as R  # noqa: E402
from checks.validate import Settings  # noqa: E402
from scripts.analyze_inventory import run_analysis  # noqa: E402
from scripts.clean_data import promote_batch  # noqa: E402
from scripts.load_database import load_database  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build an isolated reviewer test scenario.")
    ap.add_argument("dest", type=Path)
    ap.add_argument("--batches", nargs="*", default=[])
    ap.add_argument("--no-db", action="store_true", help="do not load the scenario database")
    args = ap.parse_args(argv)
    dest = args.dest.resolve()
    if dest == R.ROOT or R.CLEAN_DIR.is_relative_to(dest) or (R.ROOT / "output").is_relative_to(dest):
        raise SystemExit("refusing: destination must be an isolated folder, not the project data")
    if dest.exists():
        shutil.rmtree(dest)
    clean, out = dest / "cleaned", dest / "output"
    from checks.sandbox_utils import snapshot_clean_copy
    snapshot_clean_copy(clean)                              # 16 Nov snapshot state, regardless of official runs
    for b in args.batches:
        r = promote_batch(b, Settings(clean_dir=clean, report_dir=dest / "reports"))
        print(f"{b}: {r['status']} (isolated scenario only)")
    run_analysis(clean, out)
    if not args.no_db:
        load_database(clean, out, f"sqlite:///{(dest / 'coffee_house.db').as_posix()}")
    print(f"scenario ready: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
