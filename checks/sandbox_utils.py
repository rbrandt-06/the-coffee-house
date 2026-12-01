"""
Test helper: isolated copies of the project data at the 16 Nov SNAPSHOT state.

Official runs promote batches into the real data/cleaned, so tests must not assume the
real folder is still at the snapshot. These helpers copy the real cleaned reference and
history files WITHOUT the approval ledger and approved batches (both are only ever added
by promotion), then regenerate the analysis and database from that state. The real
project data is only read.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "cleaned"


def snapshot_clean_copy(dest: Path) -> Path:
    """Copy data/cleaned as it was before any batch approval."""
    shutil.copytree(CLEAN, dest, ignore=shutil.ignore_patterns("approved_batches.csv", "new_sales", ".staging"))
    return dest


def snapshot_project(dest: Path) -> Path:
    """Isolated project root: data/raw, snapshot data/cleaned, regenerated output/ + database, manifest."""
    from scripts.analyze_inventory import run_analysis
    from scripts.load_database import load_database
    (dest / "data").mkdir(parents=True)
    shutil.copytree(ROOT / "data" / "raw", dest / "data" / "raw")
    snapshot_clean_copy(dest / "data" / "cleaned")
    run_analysis(dest / "data" / "cleaned", dest / "output")
    load_database(dest / "data" / "cleaned", dest / "output", f"sqlite:///{(dest / 'output' / 'coffee_house.db').as_posix()}")
    (dest / "checks").mkdir()
    shutil.copy2(ROOT / "checks" / "raw_manifest.json", dest / "checks" / "raw_manifest.json")
    return dest
