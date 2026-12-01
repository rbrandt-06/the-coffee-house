"""
Step 11 of /run-pipeline: publish a PROMOTED run from the local SQLite database to the assigned cloud MySQL
database, behind its own human approval gate.

    python scripts/pipeline.py publish-cloud <run_id> --dry-run
    python scripts/pipeline.py publish-cloud <run_id> --approved-by "<user>" --approval "publish <run_id>"

Gates (all must pass, otherwise nothing is written):
  G1  the run was reviewed (reviewer PASS), approved by the user and PROMOTED (status PROMOTED, or a previous
      publish attempt of this run that was refused/rolled back);
  G2  the local live state IS this run: ledger and pipeline_status end with this run's batch, the live figures
      equal the run's reviewed figures, the live data fingerprint equals the one recorded at promotion (runs
      promoted before this step existed have no recorded fingerprint; that is stated in the log), and every
      post-promotion check passes again now;
  G3  a separate, explicit publish approval: --approved-by plus the user's exact words, which must contain
      "publish" and the run id (a promotion approval cannot be reused);
  G4  the target is the assigned database over TLS (scripts/migrate_to_mysql.check_target);
  G5  stale-overwrite guard: the cloud approval ledger must be a strict prefix of the local one ("cloud is
      behind"). If the cloud has a batch the local state lacks, or the same batches with different content, the
      publish is refused. Identical content means there is nothing to publish.

Then: back up the cloud's 14 tables to work/cloud/backups/<stamp>_<run_id>_cloud_before.db (git-ignored) and
prove the backup matches the cloud (per-table SHA-256); replace the 14 tables' contents in ONE transaction;
verify (per-table SHA-256 vs local, cell-by-cell vs the cleaned data and outputs, run figures). If verification
fails, the backup is restored in one transaction and the restore is verified. The result is written to the run
log (section "11. Cloud publication") and to work/cloud/<stamp>_publish_<run_id>.json. Nothing here prints or
logs credentials.

--dry-run runs G1, G2, G4, G5 and the backup (read-only on the cloud) and writes evidence only to work/cloud/;
it never writes to the cloud database and never changes the run log.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from sqlalchemy import create_engine, insert, inspect, select, text
from sqlalchemy.engine import Engine

from checks.verify_database import verify
from scripts.load_database import TABLES, metadata
from scripts.migrate_to_mysql import check_target, inspect_remote, mysql_engine, mysql_url, table_digest
from scripts.path_redaction import redact_personal_paths
from scripts.pipeline import (PipelineError, Paths, Run, key_figures, live_fingerprint, now, run_checks)

PUBLISHABLE = ("PROMOTED", "PUBLISHED_CLOUD", "PUBLISH_REFUSED", "PUBLISH_FAILED_ROLLED_BACK")
FIGURE_KEYS = ("as_of_date", "approved_batches", "order_count", "total_order_cost", "projected_waste_cost_7d",
               "status_counts")
SECTION = "11. Cloud publication"


@dataclass
class CloudTarget:
    """Where to publish. Production = the assigned MySQL database; tests use a SQLite stand-in."""
    engine: Engine
    label: str
    check: Callable[[], dict]
    verify_url: str
    allow_remote: bool
    secrets: list[str] = field(default_factory=list)

    def redact(self, s: str) -> str:
        s = str(s)
        for v in sorted(self.secrets, key=len, reverse=True):
            if v and len(v) >= 2:
                s = s.replace(v, "<redacted>")
        return redact_personal_paths(s)[0]


def assigned_mysql_target() -> CloudTarget:
    from scripts.cloud_config import load_config
    cfg = load_config()
    eng = mysql_engine(cfg)
    return CloudTarget(engine=eng, label="assigned cloud MySQL database (connection details not shown)",
                       check=lambda: check_target(eng, cfg),
                       verify_url=mysql_url(cfg).render_as_string(hide_password=False), allow_remote=True,
                       secrets=[s for s in cfg.secrets() if s != str(cfg.port)])


def sqlite_target(db: Path) -> CloudTarget:
    """Test stand-in for the cloud database (never the live cloud)."""
    url = f"sqlite:///{db.as_posix()}"
    return CloudTarget(engine=create_engine(url), label=f"TEST stand-in (SQLite file {db.name})",
                       check=lambda: {"assigned_database": True, "tls": "n/a (local test stand-in)"},
                       verify_url=url, allow_remote=False)


# ---------------------------------------------------------------------------
# State of each side
# ---------------------------------------------------------------------------
def _state(engine: Engine) -> dict:
    with engine.connect() as c:
        ledger = [r[0] for r in c.execute(text("SELECT batch_file FROM approved_batches ORDER BY first_date, batch_file"))]
        ps = {k: v for k, v in c.execute(select(TABLES["pipeline_status"])).all()}
        digests = {t.name: table_digest(c, t) for t in metadata.sorted_tables}
    return {"ledger": ledger, "pipeline_status": ps, "digests": digests}


def local_state(p: Paths) -> dict:
    eng = create_engine(f"sqlite:///file:{p.db.as_posix()}?mode=ro&uri=true")
    try:
        return _state(eng)
    finally:
        eng.dispose()


def cloud_state(target: CloudTarget) -> dict:
    info = inspect_remote(target.engine)
    present = info["project_tables_already_present"]
    if info["name_collisions_with_different_schema"]:
        raise PipelineError(f"cloud tables with project names but a different schema: "
                            f"{info['name_collisions_with_different_schema']}; refusing")
    if not present:
        return {"empty": True, "ledger": [], "pipeline_status": {}, "digests": {}, "unrelated_tables": len(info["unrelated_tables"])}
    if len(present) != len(TABLES):
        raise PipelineError(f"only {len(present)}/{len(TABLES)} project tables exist in the cloud; refusing")
    return {"empty": False, **_state(target.engine), "unrelated_tables": len(info["unrelated_tables"])}


def compare(local: dict, cloud: dict) -> str:
    """'empty' | 'behind' (publish) | 'identical' (nothing to do) | 'same_batches_different_content' | 'ahead' | 'diverged'."""
    lo, cl = local["ledger"], cloud["ledger"]
    if cloud.get("empty"):
        return "empty"
    if cl == lo:
        return "identical" if cloud["digests"] == local["digests"] else "same_batches_different_content"
    if lo[:len(cl)] == cl:
        las, cas = local["pipeline_status"].get("analysis_as_of_date", ""), cloud["pipeline_status"].get("analysis_as_of_date", "")
        return "behind" if cas <= las else "diverged"
    if cl[:len(lo)] == lo:
        return "ahead"
    return "diverged"


GUARD_TEXT = {
    "empty": "cloud has no project tables yet: first publication",
    "behind": "cloud holds an older approved state (its ledger is a prefix of the local ledger): publish",
    "identical": "cloud already holds exactly this state: nothing to publish",
    "same_batches_different_content": "cloud holds the same batches but different content: REFUSED (investigate first)",
    "ahead": "cloud holds NEWER data (batches the local state does not have): REFUSED, an older run must not overwrite it",
    "diverged": "cloud and local approval histories differ: REFUSED",
}


# ---------------------------------------------------------------------------
# Gates G1-G3
# ---------------------------------------------------------------------------
def gates(run: Run, approved_by: str, approval: str, dry_run: bool) -> list[tuple[str, bool, str]]:
    st, p = run.state, run.p
    hist = [h["status"] for h in st.get("history", [])]
    res = []
    g1 = st.get("status") in PUBLISHABLE and "REVIEW_PASSED" in hist and "APPROVED" in hist and "PROMOTED" in hist
    report = p.runs / f"{run.id}_reviewer_report.md"
    res.append(("G1 reviewed (PASS), approved and promoted", g1 and report.exists(),
                f"status {st.get('status')}; history {' > '.join(dict.fromkeys(hist))}; reviewer report "
                f"{'present' if report.exists() else 'MISSING'}"))
    if not res[-1][1]:
        return res
    batch = st["batch"]
    loc = local_state(p)
    live_figs = key_figures(p.out)
    same_figs = all(live_figs.get(k) == st["figures"].get(k) for k in FIGURE_KEYS)
    fp = st.get("promoted_fingerprint")
    fp_ok = (live_fingerprint(p) == fp) if fp else None
    checks_ok, _ = run_checks(p, p.clean, p.out, p.db)
    g2 = (loc["ledger"][-1:] == [batch] and loc["pipeline_status"].get("latest_approved_batch") == batch
          and same_figs and fp_ok is not False and checks_ok)
    res.append(("G2 local live state is this run", g2,
                f"ledger ends with {loc['ledger'][-1] if loc['ledger'] else 'nothing'}; latest batch "
                f"{loc['pipeline_status'].get('latest_approved_batch')}; figures = reviewed figures: {same_figs}; "
                f"fingerprint vs promotion: {'match' if fp_ok else ('MISMATCH' if fp_ok is False else 'not recorded (run promoted before this step existed)')}; "
                f"post-promotion checks re-run: {'PASS' if checks_ok else 'FAIL'}"))
    if dry_run:
        res.append(("G3 explicit publish approval", True, "not needed for --dry-run (nothing is written)"))
    else:
        words = approval.strip().lower()
        g3 = bool(approved_by.strip()) and "publish" in words and run.id.lower() in words
        res.append(("G3 explicit publish approval", g3,
                    f"by {approved_by or '(none)'}: \"{approval}\"" + ("" if g3 else
                    " (must be the user's own words containing 'publish' and the run id)")))
    return res


# ---------------------------------------------------------------------------
# Backup, copy, verify, restore
# ---------------------------------------------------------------------------
def backup_cloud(target: CloudTarget, dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    bk = create_engine(f"sqlite:///{dest.as_posix()}")
    metadata.create_all(bk)
    with target.engine.connect() as c:
        data = {t.name: [dict(r._mapping) for r in c.execute(select(t))] for t in metadata.sorted_tables}
        cloud_d = {t.name: table_digest(c, t) for t in metadata.sorted_tables}
    with bk.begin() as b:
        for t in metadata.sorted_tables:
            if data[t.name]:
                b.execute(insert(t), data[t.name])
    with bk.connect() as b:
        bk_d = {t.name: table_digest(b, t) for t in metadata.sorted_tables}
    bk.dispose()
    return {"file": dest, "rows": sum(len(v) for v in data.values()), "matches_cloud": bk_d == cloud_d,
            "digests": {k: v[1] for k, v in cloud_d.items()}}


def _digests(engine: Engine) -> dict[str, str]:
    with engine.connect() as c:
        return {t.name: table_digest(c, t)[1] for t in metadata.sorted_tables}


def _rows_from(engine: Engine) -> dict[str, list[dict]]:
    with engine.connect() as c:
        return {t.name: [dict(r._mapping) for r in c.execute(select(t))] for t in metadata.sorted_tables}


def replace_contents(target: CloudTarget, data: dict[str, list[dict]], _inject: str = "") -> None:
    """Delete + insert the 14 tables in ONE transaction (all or nothing)."""
    metadata.create_all(target.engine, checkfirst=True)          # only creates missing PROJECT tables
    with target.engine.begin() as conn:
        for t in reversed(metadata.sorted_tables):
            conn.execute(t.delete())
        for t in metadata.sorted_tables:
            rows = data[t.name]
            for i in range(0, len(rows), 2000):
                conn.execute(insert(t), rows[i:i + 2000])
            if _inject == "during_copy" and t.name == "sales":
                raise RuntimeError("injected test failure in the middle of the copy")


def verify_published(p: Paths, target: CloudTarget, figures: dict, batch: str) -> dict:
    loc, cl = local_state(p), _state(target.engine)
    tables = {n: loc["digests"][n] == cl["digests"][n] for n in loc["digests"]}
    cells = verify(target.verify_url, clean=p.clean, out=p.out, allow_remote=target.allow_remote)
    with target.engine.connect() as c:
        n, cost = c.execute(text("SELECT COUNT(*), COALESCE(SUM(order_cost), 0) FROM order_recommendations")).one()
    figs_ok = (cl["pipeline_status"].get("latest_approved_batch") == batch
               and cl["pipeline_status"].get("analysis_as_of_date") == figures["as_of_date"]
               and int(n) == figures["order_count"] and abs(float(cost) - figures["total_order_cost"]) < 0.005)
    return {"ok": all(tables.values()) and cells["ok"] and figs_ok,
            "tables_identical": sum(tables.values()), "tables": len(tables),
            "rows": sum(v[0] for v in cl["digests"].values()),
            "cells_compared": sum(t["cells_compared"] for t in cells["tables"]),
            "cell_mismatches": sum(t["mismatches"] for t in cells["tables"]),
            "figures_match": figs_ok, "cloud_ledger": cl["ledger"],
            "cloud_figures": {"latest_batch": cl["pipeline_status"].get("latest_approved_batch"),
                              "as_of": cl["pipeline_status"].get("analysis_as_of_date"),
                              "orders": int(n), "total_order_cost": round(float(cost), 2)}}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def publish(run_id: str, approved_by: str = "", approval: str = "", root: Path | None = None,
            target: CloudTarget | None = None, dry_run: bool = False, _inject_failure: str = "") -> dict:
    from scripts.pipeline import ROOT
    p = Paths(root or ROOT)
    run = Run(p, run_id)
    if not run.state:
        raise PipelineError(f"unknown run {run_id}")
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    evidence_dir = p.root / "work" / "cloud"
    result = {"run_id": run_id, "batch": run.state.get("batch"), "time": now(), "dry_run": dry_run}
    log: list[str] = [f"- {'DRY RUN (nothing written)' if dry_run else 'Publish attempt'} at {result['time']}"]

    def finish(outcome: str, status: str | None) -> dict:
        result["outcome"] = outcome
        evidence_dir.mkdir(parents=True, exist_ok=True)
        path = evidence_dir / f"{stamp}_{'dryrun' if dry_run else 'publish'}_{run_id}.json"
        safe = target.redact(json.dumps(result, indent=2, default=str)) if target else json.dumps(result, indent=2, default=str)
        path.write_text(safe, encoding="utf-8")
        result["evidence"] = path
        if not dry_run:
            lines = run.state.get("log", {}).get(SECTION, [])
            run.section(SECTION, lines + ([""] if lines else []) + [target.redact(l) if target else l for l in log]
                        + [f"- **Outcome: {outcome}**", f"- Evidence: `work/cloud/{path.name}`"])
            if status:
                run.set_status(status, outcome[:150])
        return result

    # G1-G3
    g = gates(run, approved_by, approval, dry_run)
    result["gates"] = [{"gate": n, "ok": ok, "detail": d} for n, ok, d in g]
    log += ["", "| Gate | Result | Detail |", "|---|---|---|"] + [f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in g]
    if not all(ok for _, ok, _ in g):
        return finish(f"REFUSED at {next(n for n, ok, _ in g if not ok).split(' ')[0]}; cloud database not contacted",
                      "PUBLISH_REFUSED" if run.state.get("status") in PUBLISHABLE else None)

    target = target or assigned_mysql_target()
    try:
        # G4 target, G5 stale guard
        tgt = target.check()
        result["target"] = {"label": target.label, **tgt}
        log.append(f"| G4 assigned database over TLS | PASS | {target.label} |")
        loc, cl = local_state(p), cloud_state(target)
        verdict = compare(loc, cl)
        result["guard"] = {"verdict": verdict, "local_ledger": loc["ledger"], "cloud_ledger": cl["ledger"],
                           "cloud_as_of": cl["pipeline_status"].get("analysis_as_of_date"),
                           "local_as_of": loc["pipeline_status"].get("analysis_as_of_date")}
        ok5 = verdict in ("empty", "behind", "identical")
        log.append(f"| G5 stale-overwrite guard | {'PASS' if ok5 else 'FAIL'} | cloud ledger {cl['ledger'] or '(empty)'} "
                   f"vs local {loc['ledger']}: {GUARD_TEXT[verdict]} |")
        if not ok5:
            return finish(f"REFUSED by the stale-overwrite guard ({verdict}); cloud database unchanged", "PUBLISH_REFUSED")

        if verdict == "identical" and not dry_run:
            return finish("NOTHING TO PUBLISH: the cloud already holds exactly this run's state", None)

        # Backup (read-only on the cloud)
        bk_file = p.root / "work" / "cloud" / "backups" / f"{stamp}_{run_id}_cloud_before.db"
        bk_file.parent.mkdir(parents=True, exist_ok=True)
        if verdict == "empty":                                   # nothing to back up; "before" = empty tables
            empty = hashlib.sha256(b"").hexdigest()
            bk = {"rows": 0, "matches_cloud": True, "digests": {t.name: empty for t in metadata.sorted_tables}}
            metadata.create_all(create_engine(f"sqlite:///{bk_file.as_posix()}"))  # empty backup for restores
        else:
            bk = backup_cloud(target, bk_file)
        result["backup"] = {"file": bk_file.relative_to(p.root).as_posix(), "rows": bk["rows"],
                            "matches_cloud": bk["matches_cloud"], "table_sha256": bk["digests"]}
        log.append(f"- Cloud backup before publishing: `{result['backup']['file']}` ({bk['rows']:,} rows; "
                   f"per-table SHA-256 identical to the cloud: {bk['matches_cloud']}) — git-ignored")
        if not bk["matches_cloud"]:
            return finish("REFUSED: the cloud backup does not match the cloud; nothing written", "PUBLISH_REFUSED")
        if verdict == "identical":
            return finish("NOTHING TO PUBLISH: the cloud already holds exactly this run's state", None)
        if dry_run:
            return finish(f"DRY RUN OK: would publish ({verdict}); cloud database not modified", None)

        # Publish: one transaction
        src = create_engine(f"sqlite:///file:{p.db.as_posix()}?mode=ro&uri=true")
        data = _rows_from(src)
        src.dispose()
        t0 = time.perf_counter()
        try:
            replace_contents(target, data, _inject_failure)
        except Exception as exc:
            unchanged = _digests(target.engine) == bk["digests"]
            result["copy_error"] = f"{type(exc).__name__}: {target.redact(exc)}"
            log.append(f"- Copy failed and the transaction was rolled back: {result['copy_error']}; cloud unchanged "
                       f"(per-table SHA-256 = backup): {unchanged}")
            return finish("FAILED during copy; rolled back, cloud unchanged" if unchanged
                          else "FAILED during copy; CLOUD STATE NOT VERIFIED", "PUBLISH_FAILED_ROLLED_BACK")
        result["copy"] = {"rows": sum(len(v) for v in data.values()), "seconds": round(time.perf_counter() - t0, 1)}
        log.append(f"- Published {result['copy']['rows']:,} rows in 14 tables in one transaction "
                   f"({result['copy']['seconds']} s)")
        if _inject_failure == "after_copy":
            with target.engine.begin() as c:                     # simulate a bad write that verification must catch
                c.execute(text("UPDATE order_recommendations SET order_cost = order_cost + 1"))

        # Verify
        v = verify_published(p, target, run.state["figures"], run.state["batch"])
        result["verification"] = v
        log.append(f"- Verification: {v['tables_identical']}/{v['tables']} tables identical to local (SHA-256); "
                   f"{v['cells_compared']:,} cells vs cleaned data/outputs, {v['cell_mismatches']} mismatches; "
                   f"cloud shows {v['cloud_figures']['latest_batch']}, as of {v['cloud_figures']['as_of']}, "
                   f"{v['cloud_figures']['orders']} orders ${v['cloud_figures']['total_order_cost']:,.2f}: "
                   f"{'PASS' if v['ok'] else 'FAIL'}")
        if not v["ok"]:
            bk_engine = create_engine(f"sqlite:///file:{bk_file.as_posix()}?mode=ro&uri=true")
            replace_contents(target, _rows_from(bk_engine))
            bk_engine.dispose()
            ok_restore = _digests(target.engine) == bk["digests"]
            result["restored_from_backup"] = ok_restore
            log.append(f"- **Verification failed: restored the cloud from the backup** in one transaction; "
                       f"restored state identical to the backup: {ok_restore}")
            return finish("FAILED verification; cloud restored from backup" if ok_restore
                          else "FAILED verification; RESTORE NOT VERIFIED", "PUBLISH_FAILED_ROLLED_BACK")
        f = run.state["figures"]
        run.section("Final status", run.state.get("log", {}).get("Final status", []) +
                    ["", f"**PUBLISHED TO CLOUD** ({now()}): the assigned cloud database now holds `{run.state['batch']}` "
                         f"(as of {f['as_of_date']}, {f['order_count']} orders ${f['total_order_cost']:,.2f}); verified."])
        return finish("PUBLISHED and verified", "PUBLISHED_CLOUD")
    except PipelineError as exc:
        log.append(f"- Stopped: {target.redact(exc)}")
        return finish(f"REFUSED: {target.redact(exc)}", "PUBLISH_REFUSED")
    finally:
        target.engine.dispose()
