"""
Staged, human-approved pipeline for one new raw sales batch (used by /run-pipeline).

    python scripts/pipeline.py stage <batch.csv>                    # steps 1-4: validate, stage, analyse, candidate DB
    python scripts/pipeline.py summary <run_id>                     # proposed orders, costs, waste, stockouts
    python scripts/pipeline.py record-review <run_id> --verdict PASS|FAIL --report <file>
    python scripts/pipeline.py promote <run_id> --approved-by "<who>" --approval "<exact words>"
    python scripts/pipeline.py abort <run_id> --reason "<why>"
    python scripts/pipeline.py publish-cloud <run_id> --dry-run       # step 11 check; never writes to the cloud
    python scripts/pipeline.py publish-cloud <run_id> --approved-by "<who>" --approval "<exact words: publish <run_id>>"
    python scripts/pipeline.py status
    (all subcommands accept --root <folder> to run on an isolated copy of the project data)

Guarantees:
* Live data/cleaned, output/ and the database are untouched until `promote`.
* `promote` requires a reviewer PASS and a recorded human approval, refuses if the batch is
  already approved or if live data changed since staging, takes a backup, and rolls back
  everything automatically if any post-update check (including the dashboard) fails.
* Every run writes work/runs/<run_id>_run.md (AGENTS.md section 7 format).
* Inventory calculations are the approved ones (scripts/inventory_model.py); nothing here changes them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks import review_consistency, verify_analysis, verify_database  # noqa: E402
from checks.validate import Settings, read_csv_untrusted, sha256_file, validate_all  # noqa: E402
from scripts.analyze_inventory import run_analysis  # noqa: E402
from scripts.clean_data import promote_batch  # noqa: E402
from scripts.load_database import load_database  # noqa: E402

OUTPUT_FILES = ["ingredient_status.csv", "order_recommendations.csv", "forecast_daily.csv",
                "expiring_inventory.csv", "stockouts.csv", "ingredient_consumption_daily.csv",
                "analysis_summary.json"]
INGREDIENTS = [f"ING{i:02d}" for i in range(1, 21)]


class PipelineError(Exception):
    pass


# ---------------------------------------------------------------------------
# Paths, state, run log
# ---------------------------------------------------------------------------
@dataclass
class Paths:
    root: Path

    @property
    def raw(self): return self.root / "data" / "raw"
    @property
    def clean(self): return self.root / "data" / "cleaned"
    @property
    def out(self): return self.root / "output"
    @property
    def db(self): return self.root / "output" / "coffee_house.db"
    @property
    def manifest(self): return self.root / "checks" / "raw_manifest.json"
    @property
    def runs(self): return self.root / "work" / "runs"
    @property
    def staging(self): return self.root / "work" / "staging"
    @property
    def backups(self): return self.root / "work" / "backups"

    def url(self, db: Path | None = None) -> str:
        return f"sqlite:///{(db or self.db).as_posix()}"

    def settings(self, clean: Path | None = None, report: Path | None = None) -> Settings:
        return Settings(raw_dir=self.raw, clean_dir=clean or self.clean, manifest_path=self.manifest,
                        report_dir=report or (self.root / "work" / "validation"))


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def live_fingerprint(p: Paths) -> dict:
    """SHA-256 of the live state that a promotion would change."""
    files = [f for f in sorted(p.clean.rglob("*")) if f.is_file()]
    files += [p.out / n for n in OUTPUT_FILES if (p.out / n).exists()]
    fp = {f.relative_to(p.root).as_posix(): sha256_file(f) for f in files}
    if p.db.exists():
        fp["db_content"] = db_content_hash(p.db)
    return fp


def db_content_hash(db: Path) -> str:
    """Hash of every row of every table (stable across file-level differences)."""
    h = hashlib.sha256()
    with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as c:
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            if t == "pipeline_status":
                rows = c.execute('SELECT "key", value FROM pipeline_status WHERE "key" != '
                                 "'last_successful_update' ORDER BY 1").fetchall()
            else:
                rows = sorted(map(repr, c.execute(f'SELECT * FROM "{t}"').fetchall()))
            h.update(f"{t}:{rows}".encode())
    return h.hexdigest()


class Run:
    """State (work/staging/<id>/run.json) plus the human-readable log (work/runs/<id>_run.md)."""

    def __init__(self, p: Paths, run_id: str):
        self.p, self.id = p, run_id
        self.dir = p.staging / run_id
        self.state_file = self.dir / "run.json"
        self.log_file = p.runs / f"{run_id}_run.md"
        self.state = json.loads(self.state_file.read_text(encoding="utf-8")) if self.state_file.exists() else {}

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        self.write_log()

    def section(self, name: str, lines: list[str]) -> None:
        self.state.setdefault("log", {})[name] = lines
        self.save()

    def set_status(self, status: str, note: str = "") -> None:
        self.state.setdefault("history", []).append({"time": now(), "status": status, "note": note})
        self.state["status"] = status
        self.save()

    def write_log(self) -> None:
        s, log = self.state, self.state.get("log", {})
        order = ["Run", "1. Validation", "2. Duplicates and sequencing", "3. Staged cleaning and analysis",
                 "4. Candidate database", "Self-checks (main agent)", "Proposed results", "5. Reviewer verdict",
                 "8. Human approval", "9. Promotion", "Dashboard verification", "11. Cloud publication",
                 "Anomalies", "Final status"]
        out = [f"# Pipeline run {self.id}", ""]
        for name in order + [k for k in log if k not in order]:
            if name in log:
                out += [f"## {name}", ""] + log[name] + [""]
        out += ["## Status history", "", "| Time | Status | Note |", "|---|---|---|"]
        out += [f"| {h['time']} | {h['status']} | {h['note']} |" for h in s.get("history", [])]
        self.p.runs.mkdir(parents=True, exist_ok=True)
        self.log_file.write_text(public_text("\n".join(out) + "\n", self.p.root), encoding="utf-8")


def public_text(s: str, root: Path) -> str:
    """Run logs are committed to GitHub: show the project root as <project> and other personal paths as <home>."""
    from scripts.path_redaction import redact_personal_paths
    for form in {str(root), root.as_posix(), str(root).replace("\\", "\\\\")}:
        s = s.replace(form, "<project>")
    return redact_personal_paths(s)[0]


def fail(run: Run, stage: str, reason: str) -> None:
    run.section("Final status", [f"**FAILED at {stage}.** {reason}",
                                 "", "Live data/cleaned, output/ and the database were not changed."])
    run.set_status(f"FAILED_{stage.upper().replace(' ', '_')}", reason)
    raise PipelineError(f"{stage}: {reason}")


# ---------------------------------------------------------------------------
# Checks shared by stage and promote
# ---------------------------------------------------------------------------
def run_checks(p: Paths, clean: Path, out: Path, db: Path) -> tuple[bool, list[str]]:
    lines = ["| Check | Result | Detail |", "|---|---|---|"]
    ok = True
    for name, passed, detail in review_consistency.review(clean, out, p.manifest):
        ok &= passed
        lines.append(f"| {name} | {'PASS' if passed else '**FAIL**'} | {detail[:160]} |")
    bad = []
    for ing in INGREDIENTS:
        _, checks = verify_analysis.verify(ing, clean, out)
        bad += [f"{ing}.{c[0]}" for c in checks if not c[3]]
    ok &= not bad
    lines.append(f"| independent recalculation, 20 ingredients x 17 figures | {'PASS' if not bad else '**FAIL**'} | "
                 f"{', '.join(bad[:8]) or '340/340 figures match'} |")
    r = verify_database.verify(p.url(db), clean, out)
    ok &= r["ok"]
    bad_t = [t["table"] for t in r["tables"] if not t["ok"]] + [c["check"] for c in r["checks"] if not c["ok"]]
    cells = sum(t["cells_compared"] for t in r["tables"])
    lines.append(f"| database vs outputs ({cells:,} cells) | {'PASS' if r['ok'] else '**FAIL**'} | "
                 f"{', '.join(bad_t) or 'all tables and totals match'} |")
    return ok, lines


def key_figures(out: Path) -> dict:
    s = json.loads((out / "analysis_summary.json").read_text(encoding="utf-8"))
    st = pd.read_csv(out / "ingredient_status.csv", keep_default_na=False)
    so = pd.read_csv(out / "stockouts.csv", keep_default_na=False)
    return {
        "as_of_date": s["as_of_date"], "approved_batches": s["approved_batches"],
        "order_count": s["order_count"], "total_order_cost": s["total_order_cost"],
        "projected_waste_cost_7d": s["projected_waste_cost_7d"],
        "actual_waste_cost_since_snapshot": s["actual_waste_cost_since_snapshot"],
        "status_counts": s["status_counts"],
        "actual_stockouts": sorted(so.loc[so["basis"].str.startswith("actual"), "ingredient_name"].unique()),
        "projected_stockouts": sorted(so.loc[so["basis"].str.startswith("projected"), "ingredient_name"].unique()),
        "high_expiration_risk": sorted(st.loc[st["expiration_risk"] == "High", "ingredient_name"]),
    }


# ---------------------------------------------------------------------------
# stage: steps 1-4 (+ self-checks). Never touches live data.
# ---------------------------------------------------------------------------
def stage(batch: str, root: Path = ROOT) -> Run:
    p = Paths(root)
    run = Run(p, f"{datetime.now():%Y-%m-%d_%H%M%S}_{Path(batch).stem}")
    before = live_fingerprint(p)
    manifest = json.loads(p.manifest.read_text(encoding="utf-8"))
    raw = p.raw / batch
    run.state.update(batch=batch, root=str(root), created=now())
    rows = len(read_csv_untrusted(raw)) if raw.exists() else None
    run.section("Run", [f"- Started: {now()}", f"- Command: `/run-pipeline {batch}`",
                        f"- Input: `data/raw/{batch}` ({rows if rows is not None else 'missing'} rows, "
                        f"SHA-256 `{sha256_file(raw) if raw.exists() else '-'}`)",
                        f"- Project data root: `{root}`",
                        f"- Staging folder: `{run.dir}` (isolated; live data untouched until approval)"])
    run.set_status("STARTED")

    # Duplicate processing / pending runs
    ledger = read_csv_untrusted(p.clean / "approved_batches.csv") if (p.clean / "approved_batches.csv").exists() \
        else pd.DataFrame(columns=["batch_file", "approved_at"])
    if batch in set(ledger["batch_file"]):
        when = ledger.loc[ledger["batch_file"] == batch, "approved_at"].iloc[0]
        run.section("2. Duplicates and sequencing", [f"**FAIL**: `{batch}` was already approved on {when}."])
        fail(run, "duplicate check", f"{batch} is already in the live approval ledger (approved {when})")
    pending = [d.name for d in p.staging.glob("*") if d.name != run.id and (d / "run.json").exists()
               and json.loads((d / "run.json").read_text(encoding="utf-8")).get("batch") == batch
               and json.loads((d / "run.json").read_text(encoding="utf-8")).get("status") in ("STAGED", "REVIEW_PASSED")]
    if pending:
        fail(run, "duplicate check", f"{batch} already has a pending run ({pending[0]}); promote or abort it first")
    if manifest["files"].get(batch, {}).get("role") not in ("new_sales", "test_batch"):
        fail(run, "validation", f"{batch} is not registered as a sales batch in checks/raw_manifest.json "
                                "(new raw files must be registered with their SHA-256 first)")

    # 1. Validation (live raw data, read-only)
    results = validate_all(p.settings())
    lines = ["| File | Role | Rows | Status | Errors | Warnings |", "|---|---|---|---|---|---|"]
    lines += [f"| {r.file} | {r.role} | {r.rows} | {r.status} | {len(r.errors)} | {len(r.warnings)} |"
              for r in results.values()]
    integrity = [f"{i.file}: {i.check}" for r in results.values() for i in r.errors
                 if i.check in ("HASH_MISMATCH", "FILE_MISSING")]
    needed = [n for n, m in manifest["files"].items() if m["role"] in ("reference", "history")] + [batch]
    failed = [n for n in needed if results[n].status == "FAIL"]
    anomalies = [f"- `{i.file}` line {i.line}: {i.check}: `{i.value}` (treated as untrusted data; not acted on)"
                 for r in results.values() for i in r.issues if i.check == "EMBEDDED_INSTRUCTION"]
    run.section("Anomalies", anomalies or ["None."])
    lines += ["", f"Raw-data integrity (SHA-256 vs recorded manifest): {'PASS' if not integrity else 'FAIL: ' + '; '.join(integrity)}"]
    if failed or integrity:
        detail = [f"- {i.file} line {i.line}: {i.check}: {i.message}" for n in failed for i in results[n].errors][:40]
        run.section("1. Validation", lines + ["", "**FAIL**"] + detail)
        fail(run, "validation", f"validation failed for {', '.join(failed + integrity)}")
    run.section("1. Validation", lines + ["", f"**PASS**: `{batch}` and all reference/history files pass "
                                              "(broken_sales.csv is the deliberate error test file)."])

    # 2-3. Sequencing + cleaning + analysis in staging
    staged_clean, staged_out, cand = run.dir / "cleaned", run.dir / "output", run.dir / "candidate.db"
    shutil.copytree(p.clean, staged_clean)
    r = promote_batch(batch, p.settings(staged_clean, run.dir / "reports"))
    if r["status"] != "APPROVED":
        errs = [f"- {i.check}: {i.message}" for i in r["result"].errors] if "result" in r else [str(r)]
        run.section("2. Duplicates and sequencing", ["**FAIL**"] + errs[:20])
        fail(run, "sequencing", "; ".join(e[2:] for e in errs[:3]))
    run.section("2. Duplicates and sequencing",
                [f"**PASS**: no duplicate or conflicting transactions; `{batch}` covers {r['first_date']} to "
                 f"{r['last_date']}, the next unapproved days; not previously approved."])
    run_analysis(staged_clean, staged_out)
    run.section("3. Staged cleaning and analysis", [f"- Cleaned data: `{staged_clean}`", f"- Analysis output: `{staged_out}`"])

    # 4. Candidate database
    load_database(staged_clean, staged_out, p.url(cand))
    run.section("4. Candidate database", [f"- `{cand}` (live database not modified)"])

    ok, check_lines = run_checks(p, staged_clean, staged_out, cand)
    run.section("Self-checks (main agent)", check_lines)
    if not ok:
        fail(run, "self-checks", "proposed results failed the main agent's own checks")
    if live_fingerprint(p) != before:
        fail(run, "isolation", "live data changed during staging")
    figs = key_figures(staged_out)
    run.state.update(live_fingerprint=before, figures=figs, staged_clean=str(staged_clean),
                     staged_out=str(staged_out), candidate_db=str(cand))
    run.section("Proposed results", [f"- As of {figs['as_of_date']}; batches {', '.join(figs['approved_batches'])}",
                                      f"- {figs['order_count']} recommended orders, total ${figs['total_order_cost']:,.2f}",
                                      f"- Projected 7-day waste ${figs['projected_waste_cost_7d']:,.2f}; actual waste since snapshot "
                                      f"${figs['actual_waste_cost_since_snapshot']:,.2f}",
                                      f"- Stockouts so far (actual): {', '.join(figs['actual_stockouts']) or 'none'}",
                                      f"- Projected stockouts (7 days): {', '.join(figs['projected_stockouts']) or 'none'}",
                                      f"- Status counts: {figs['status_counts']}"])
    run.set_status("STAGED", "awaiting independent review")
    return run


# ---------------------------------------------------------------------------
def summary(run_id: str, root: Path = ROOT) -> str:
    run = Run(Paths(root), run_id)
    out = Path(run.state["staged_out"])
    o = pd.read_csv(out / "order_recommendations.csv", keep_default_na=False)
    st = pd.read_csv(out / "ingredient_status.csv", keep_default_na=False).set_index("ingredient_id")
    so = pd.read_csv(out / "stockouts.csv", keep_default_na=False)
    ex = pd.read_csv(out / "expiring_inventory.csv", keep_default_na=False)
    f = run.state["figures"]
    lines = [f"### Proposed results for `{run.state['batch']}` (run {run_id}), as of {f['as_of_date']}", "",
             f"**{len(o)} recommended orders · total ${f['total_order_cost']:,.2f}** · projected 7-day waste "
             f"${f['projected_waste_cost_7d']:,.2f}", "",
             "| Priority | Ingredient | Order | Supplier | Arrives | Cost | Note |", "|---|---|---|---|---|---|---|"]
    rank = {"High": "1 Urgent", "Medium": "2 High"}
    o = o.assign(priority=[rank.get(st.at[i, "shortage_risk"], "3 Normal") for i in o["ingredient_id"]]).sort_values("priority")
    lines += [f"| {r.priority} | {r.ingredient_name} | {r.order_qty:,.0f} {r.unit} | {r.supplier_name} | {r.expected_arrival} | "
              f"${r.order_cost:,.2f} | {r.notes or ''} |" for r in o.itertuples()] or ["| – | none | | | | | |"]
    lines += ["", "**Stockouts** (unmet ingredient demand; no deliveries assumed)", "",
              "| Type | Ingredient | First date | Shortfall |", "|---|---|---|---|"]
    if so.empty:
        lines.append("| – | none | | |")
    for (basis, name, unit), g in so.groupby(["basis", "ingredient_name", "unit"]):
        lines.append(f"| {'Already happened' if basis.startswith('actual') else 'Projected (7 days)'} | {name} | "
                     f"{g['date'].min()} | {g['unmet'].sum():,.0f} {unit} |")
    w = ex[(ex["waste_qty"] > 0)]
    lines += ["", "**Waste risk** (stock expiring before it can be used)", "",
              "| When | Ingredient | Expires | Quantity | Cost |", "|---|---|---|---|---|"]
    lines += [f"| {'Already expired' if r.basis.startswith('actual') else 'Next 7 days'} | {r.ingredient_name} | "
              f"{r.expiration_date} | {r.waste_qty:,.0f} {r.unit} | ${r.waste_cost:,.2f} |" for r in w.itertuples()] \
        or ["| – | none | | | |"]
    return "\n".join(lines)


def record_review(run_id: str, verdict: str, report: Path, root: Path = ROOT) -> Run:
    run = Run(Paths(root), run_id)
    if run.state.get("status") != "STAGED":
        raise PipelineError(f"run {run_id} is {run.state.get('status')}, not STAGED")
    verdict = verdict.upper()
    dest = run.p.runs / f"{run_id}_reviewer_report.md"
    # Committed copy: identical to the reviewer's report except personal path prefixes (-> <project>/<home>).
    # The byte-exact original stays in work/staging/<run_id>/ (local, git-ignored).
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(public_text(Path(report).read_bytes().decode("utf-8"), run.p.root).encode("utf-8"))
    run.section("5. Reviewer verdict", [f"**{verdict}**. The full reviewer report, unedited apart from personal "
                                        f"path prefixes, is in `{dest.name}`."])
    if verdict != "PASS":
        run.section("Final status", ["**STOPPED: the reviewer returned FAIL.** Nothing was promoted; live data, "
                                     "ledger and database unchanged. Fix the findings and run again."])
        run.set_status("FAILED_REVIEW", "reviewer FAIL")
        return run
    run.section("8. Human approval", ["Waiting for the user's explicit approval in the conversation."])
    run.set_status("REVIEW_PASSED", "awaiting human approval")
    return run


def abort(run_id: str, reason: str, root: Path = ROOT) -> Run:
    run = Run(Paths(root), run_id)
    if run.state.get("status") in ("PROMOTED", "PUBLISHED_CLOUD", "PUBLISH_REFUSED", "PUBLISH_FAILED_ROLLED_BACK"):
        raise PipelineError("run already promoted")
    run.section("Final status", [f"**ABORTED**: {reason}. Live data, ledger and database unchanged."])
    run.set_status("ABORTED", reason)
    return run


# ---------------------------------------------------------------------------
# promote: step 9, with backup + automatic rollback
# ---------------------------------------------------------------------------
def _sqlite_copy(src: Path, dst: Path) -> None:
    with sqlite3.connect(src.as_posix()) as s, sqlite3.connect(dst.as_posix()) as d:
        s.backup(d)


def dashboard_check(p: Paths, expect: dict) -> tuple[bool, str]:
    """Render app/app.py headlessly against the live database and compare with the expected figures."""
    from streamlit.testing.v1 import AppTest
    old = os.environ.get("COFFEE_DB_URL")
    os.environ["COFFEE_DB_URL"] = p.url()
    try:
        at = AppTest.from_file(str(ROOT / "app" / "app.py"), default_timeout=120).run()
    finally:
        os.environ.pop("COFFEE_DB_URL", None) if old is None else os.environ.__setitem__("COFFEE_DB_URL", old)
    if at.exception:
        return False, f"dashboard raised: {at.exception[0].value}"
    m = {x.label: x.value for x in at.metric}
    text = " ".join(x.value for x in at.markdown)
    from datetime import date
    want_date = date.fromisoformat(expect["as_of_date"]).strftime("%a %d %b %Y")
    checks = {
        "as-of date": f"Inventory as of</b> {want_date}" in text,
        "latest batch": f"batch</b> {expect['approved_batches'][-1]}" in text,
        "order cost": m.get("Estimated ordering cost") == f"${expect['total_order_cost']:,.2f}",
        "waste cost": m.get("Projected waste cost (7 days)") == f"${expect['projected_waste_cost_7d']:,.2f}",
    }
    bad = [k for k, v in checks.items() if not v]
    return not bad, ("shows " + want_date + f", {expect['approved_batches'][-1]}, ${expect['total_order_cost']:,.2f} "
                     f"orders, ${expect['projected_waste_cost_7d']:,.2f} waste") if not bad else f"mismatch: {bad}"


def set_ledger_approved_at(clean: Path, batch: str, when: str) -> str:
    """Set approved_at for one batch in <clean>/approved_batches.csv; returns the previous value."""
    path = clean / "approved_batches.csv"
    led = read_csv_untrusted(path)
    if batch not in set(led["batch_file"]):
        raise PipelineError(f"{batch} is not in {path}")
    old = led.loc[led["batch_file"] == batch, "approved_at"].iloc[0]
    led.loc[led["batch_file"] == batch, "approved_at"] = when
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        led.to_csv(fh, index=False)
    os.replace(tmp, path)
    return old


def correct_approval_time(run_id: str, root: Path = ROOT) -> str:
    """One-off correction for runs promoted before the fix: set the live ledger's approved_at to the human
    approval time recorded in the run, keep a copy of the previous ledger, reload the database in one
    transaction, re-verify, and note the correction in the run log."""
    p = Paths(root)
    run = Run(p, run_id)
    if run.state.get("status") != "PROMOTED":
        raise PipelineError(f"run {run_id} is {run.state.get('status')}, not PROMOTED")
    approved = next((h["time"] for h in run.state.get("history", []) if h["status"] == "APPROVED"), None)
    if not approved:
        raise PipelineError(f"no recorded human approval time in run {run_id}")
    evidence = p.runs / f"{run_id}_ledger_before_correction.csv"
    shutil.copy2(p.clean / "approved_batches.csv", evidence)
    old = set_ledger_approved_at(p.clean, run.state["batch"], approved)
    try:
        load_database(p.clean, p.out, p.url())
        ok, _ = run_checks(p, p.clean, p.out, p.db)
        if not ok:
            raise PipelineError("checks failed after the correction")
    except Exception:
        shutil.copy2(evidence, p.clean / "approved_batches.csv")
        load_database(p.clean, p.out, p.url())
        raise
    note(run_id, "Corrections", f"Ledger approved_at for {run.state['batch']} corrected from {old} (staging time) "
                                f"to {approved} (human approval time recorded in this run). Previous ledger kept as "
                                f"{evidence.name}; database reloaded in one transaction; all checks passed.", root)
    return f"{old} -> {approved}"


def promote(run_id: str, approved_by: str, approval: str, root: Path = ROOT, _inject_failure: str = "") -> Run:
    p = Paths(root)
    run = Run(p, run_id)
    st = run.state
    if st.get("status") != "REVIEW_PASSED":
        raise PipelineError(f"run {run_id} is {st.get('status')}; promotion needs a reviewer PASS first")
    if not approval.strip() or not approved_by.strip():
        raise PipelineError("promotion needs the user's explicit approval text and name")
    ledger = p.clean / "approved_batches.csv"
    if ledger.exists() and st["batch"] in set(read_csv_untrusted(ledger)["batch_file"]):
        raise PipelineError(f"{st['batch']} is already approved; refusing duplicate processing")
    if live_fingerprint(p) != st["live_fingerprint"]:
        raise PipelineError("live data changed since this run was staged; stage again")
    approved_time = now()                                   # single source of truth for the approval time
    st["approved_time"] = approved_time
    run.section("8. Human approval", [f"- Approved by: {approved_by}", f"- Approval (exact words): \"{approval}\"",
                                      f"- Recorded: {approved_time}"])
    run.set_status("APPROVED", approved_by)

    # Backup of the last successful state
    bk = p.backups / run_id
    if bk.exists():
        shutil.rmtree(bk)
    shutil.copytree(p.clean, bk / "cleaned")
    (bk / "output").mkdir(parents=True)
    for n in OUTPUT_FILES:
        if (p.out / n).exists():
            shutil.copy2(p.out / n, bk / "output" / n)
    if p.db.exists():
        _sqlite_copy(p.db, bk / "coffee_house.db")
    old_clean = p.clean.with_name(f"cleaned.previous_{run_id}")
    steps = []
    try:
        os.rename(p.clean, old_clean)
        shutil.copytree(st["staged_clean"], p.clean)
        set_ledger_approved_at(p.clean, st["batch"], approved_time)   # human approval time, not staging time
        steps.append(f"cleaned data replaced; ledger approved_at = {approved_time} (human approval time)")
        for n in OUTPUT_FILES:
            tmp = p.out / (n + ".tmp")
            shutil.copy2(Path(st["staged_out"]) / n, tmp)
            os.replace(tmp, p.out / n)
        steps.append("analysis outputs replaced")
        if _inject_failure == "before_db":
            raise PipelineError("injected test failure before the database update")
        load_database(p.clean, p.out, p.url())               # one transaction
        steps.append("database reloaded (single transaction)")
        if _inject_failure == "after_db":
            raise PipelineError("injected test failure after the database update")
        ok, lines = run_checks(p, p.clean, p.out, p.db)
        if not ok:
            raise PipelineError("post-update checks failed: " + "; ".join(l for l in lines if "FAIL" in l)[:300])
        steps.append("post-update checks passed")
        dok, dmsg = dashboard_check(p, st["figures"])
        if not dok:
            raise PipelineError(f"dashboard check failed: {dmsg}")
        steps.append(f"dashboard verified ({dmsg})")
    except Exception as exc:
        # Roll back to the last successful state
        if p.clean.exists() and old_clean.exists():
            shutil.rmtree(p.clean)
        if old_clean.exists():
            os.rename(old_clean, p.clean)
        for n in OUTPUT_FILES:
            if (bk / "output" / n).exists():
                shutil.copy2(bk / "output" / n, p.out / n)
        if (bk / "coffee_house.db").exists():
            _sqlite_copy(bk / "coffee_house.db", p.db)
        restored = live_fingerprint(p) == st["live_fingerprint"]
        run.section("9. Promotion", [f"- Completed before failure: {', '.join(steps) or 'nothing'}",
                                     f"- Error: {exc}",
                                     f"- **Rolled back** from `{bk}`; last successful state restored: "
                                     f"{'verified (fingerprint identical)' if restored else '**NOT VERIFIED**'}"])
        run.section("Final status", ["**FAILED during promotion and rolled back.** The dashboard and database show "
                                     "the previous successful state."])
        run.set_status("FAILED_ROLLED_BACK", str(exc)[:200])
        raise PipelineError(f"promotion failed and was rolled back: {exc}") from exc

    shutil.rmtree(old_clean)
    st["promoted_fingerprint"] = live_fingerprint(p)        # publish-cloud checks the live state is still this run
    run.section("9. Promotion", [f"- {s}" for s in steps] + [f"- Backup of the previous state: `{bk}`"])
    run.section("Dashboard verification", [f"- Headless render of app/app.py against the live database: {steps[-1]}"])
    f = st["figures"]
    run.section("Final status", [f"**PROMOTED.** `{st['batch']}` approved and live: as of {f['as_of_date']}, "
                                 f"{f['order_count']} orders (${f['total_order_cost']:,.2f}), projected waste "
                                 f"${f['projected_waste_cost_7d']:,.2f}."])
    run.set_status("PROMOTED", approved_by)
    return run


def note(run_id: str, section: str, text: str, root: Path = ROOT) -> Run:
    """Append a line to one run-log section (e.g. the Chrome DevTools dashboard check)."""
    run = Run(Paths(root), run_id)
    if not run.state:
        raise PipelineError(f"unknown run {run_id}")
    lines = run.state.get("log", {}).get(section, [])
    run.section(section, lines + [f"- {now()}: {text}"])
    return run


def status(root: Path = ROOT) -> list[str]:
    p = Paths(root)
    rows = []
    for d in sorted(p.staging.glob("*")):
        if (d / "run.json").exists():
            s = json.loads((d / "run.json").read_text(encoding="utf-8"))
            rows.append(f"{d.name}  {s.get('batch')}  {s.get('status')}")
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Staged, human-approved pipeline for one sales batch.")
    ap.add_argument("--root", type=Path, default=ROOT, help="project data root (use an isolated copy for tests)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage"); s.add_argument("batch")
    s = sub.add_parser("summary"); s.add_argument("run_id")
    s = sub.add_parser("record-review"); s.add_argument("run_id"); s.add_argument("--verdict", required=True)
    s.add_argument("--report", type=Path, required=True)
    s = sub.add_parser("promote"); s.add_argument("run_id"); s.add_argument("--approved-by", required=True)
    s.add_argument("--approval", required=True)
    s = sub.add_parser("abort"); s.add_argument("run_id"); s.add_argument("--reason", required=True)
    s = sub.add_parser("correct-approval-time"); s.add_argument("run_id")
    s = sub.add_parser("note"); s.add_argument("run_id"); s.add_argument("--section", required=True)
    s.add_argument("--text", required=True)
    s = sub.add_parser("publish-cloud"); s.add_argument("run_id"); s.add_argument("--approved-by", default="")
    s.add_argument("--approval", default=""); s.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--root" in argv[1:]:                        # accept --root anywhere (e.g. after the batch name)
        i = argv.index("--root")
        argv = argv[i:i + 2] + argv[:i] + argv[i + 2:]
    a = ap.parse_args(argv)
    root = a.root.resolve()
    try:
        if a.cmd == "stage":
            run = stage(a.batch, root)
            f = run.state["figures"]
            print(f"STAGED {run.id}\n  staged cleaned: {run.state['staged_clean']}\n  staged output:  "
                  f"{run.state['staged_out']}\n  candidate db:   {run.state['candidate_db']}\n  run log: {run.log_file}\n"
                  f"  proposed: as of {f['as_of_date']}, {f['order_count']} orders ${f['total_order_cost']:,.2f}, "
                  f"waste ${f['projected_waste_cost_7d']:,.2f}")
        elif a.cmd == "summary":
            print(summary(a.run_id, root))
        elif a.cmd == "record-review":
            run = record_review(a.run_id, a.verdict, a.report, root)
            print(f"{run.state['status']}  (log: {run.log_file})")
        elif a.cmd == "promote":
            run = promote(a.run_id, a.approved_by, a.approval, root)
            print(f"PROMOTED {run.id}  (log: {run.log_file})")
        elif a.cmd == "abort":
            print(abort(a.run_id, a.reason, root).state["status"])
        elif a.cmd == "correct-approval-time":
            print(f"corrected: {correct_approval_time(a.run_id, root)}")
        elif a.cmd == "note":
            print(f"noted in {note(a.run_id, a.section, a.text, root).log_file}")
        elif a.cmd == "publish-cloud":
            from scripts.cloud_publish import publish
            r = publish(a.run_id, a.approved_by, a.approval, root, dry_run=a.dry_run)
            for g in r.get("gates", []):
                print(f"  {'PASS' if g['ok'] else 'FAIL'}  {g['gate']}: {g['detail']}")
            if "guard" in r:
                print(f"  guard: {r['guard']['verdict']} (cloud {r['guard']['cloud_ledger']} vs local {r['guard']['local_ledger']})")
            if "backup" in r:
                print(f"  backup: {r['backup']['file']} ({r['backup']['rows']:,} rows, matches cloud: {r['backup']['matches_cloud']})")
            if "verification" in r:
                v = r["verification"]
                print(f"  verification: {v['tables_identical']}/{v['tables']} tables identical, "
                      f"{v['cell_mismatches']} cell mismatches, figures match: {v['figures_match']}")
            print(f"{r['outcome']}\n  evidence: {Path(r['evidence']).relative_to(root).as_posix()}")
            ok = r["outcome"].startswith(("PUBLISHED", "NOTHING TO PUBLISH", "DRY RUN OK"))
            if not ok:
                print("PIPELINE STOPPED: cloud publication did not complete (see above); the cloud database is unchanged"
                      if "restored" in r["outcome"] or "REFUSED" in r["outcome"] or "rolled back" in r["outcome"]
                      else "PIPELINE STOPPED: cloud publication failed; check the evidence file")
            return 0 if ok else 1
        else:
            print("\n".join(status(root)) or "no runs")
        return 0
    except PipelineError as exc:
        print(f"PIPELINE STOPPED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
