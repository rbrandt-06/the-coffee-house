"""
PreToolUse guard for the reviewer subagent (registered in .claude/agents/reviewer.md
frontmatter, so it applies ONLY while the reviewer runs; the main agent is unaffected).

Enforces, rather than merely instructs:
* PowerShell: only an allowlist of read-only commands. Everything else is denied,
  including compound commands, redirects, pipes and subexpressions.
* Read / Grep / Glob: only the project folder and isolated review scenarios
  (.../scratchpad/review/...). Answer keys, earlier reviews and the test harness
  are always denied.

Input: PreToolUse JSON on stdin. Output: a permission decision JSON on stdout.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKED = ("review_secret", "work\\reviewer", "work/reviewer", "make_review_scenario", "tamper")
SAFE_ARG = r"(?:[A-Za-z0-9_:\\/.=\-*]+|\"[A-Za-z0-9_:\\/.=\-* ]+\")"   # plain or double-quoted path
PY_ALLOW = re.compile(
    r"^(?:\.[\\/])?\.venv[\\/](?:scripts|bin)[\\/]python(?:3)?(?:\.exe)? +checks[\\/]"
    r"(run_checks|review_consistency|verify_analysis|verify_database)\.py((?: +" + SAFE_ARG + r")*)$", re.I)
HASH_ALLOW = re.compile(r"^(?:get-filehash(?: +-algorithm +sha256)?(?: +-(?:literal)?path)? +" + SAFE_ARG +
                        r"(?: +-algorithm +sha256)?|sha256sum +" + SAFE_ARG + r")$", re.I)


LOG = Path(__import__("os").environ.get("REVIEWER_GUARD_LOG") or ROOT / "work" / "reviewer" / "guard_decisions.jsonl")
CONTEXT: dict = {}


def log(decision: str, reason: str) -> None:
    """Evidence trail: every decision the guard makes (written by the hook, never by the reviewer)."""
    try:
        from datetime import datetime
        ti = CONTEXT.get("tool_input", {}) or {}
        target = ti.get("command") or ti.get("file_path") or ti.get("path") or ti.get("pattern") or ""
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"),
                                 "agent_type": CONTEXT.get("agent_type"), "tool": CONTEXT.get("tool_name"),
                                 "decision": decision, "target": str(target)[:300], "reason": reason}) + "\n")
    except Exception:
        pass


def decide(decision: str, reason: str) -> None:
    log(decision, reason)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "permissionDecision": decision,
                                             "permissionDecisionReason": reason}}))
    sys.exit(0)


def blocked(text: str) -> bool:
    t = text.lower()
    return any(b in t for b in BLOCKED)


def allowed_path(p: str) -> bool:
    if not p:
        return True                                   # default = project folder
    norm = p.replace("/", "\\").lower()
    root = str(ROOT).replace("/", "\\").lower()
    absolute = bool(re.match(r"^([a-z]:)?\\", norm)) or norm.startswith("~")   # C:\..., \..., /home/..., ~
    if not absolute:                                  # relative -> resolved inside the project
        return ".." not in norm
    return norm.startswith(root) or "\\scratchpad\\review\\" in norm + "\\"


def main() -> None:
    raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace").strip().lstrip("﻿")
    data = json.loads(raw)
    CONTEXT.update(data)
    # Optional: "--only-agents a,b" limits the guard to those subagent types (used by a temporary
    # session-wide test hook). Calls from other agents, including the main agent, get no decision.
    if "--only-agents" in sys.argv:
        allowed = sys.argv[sys.argv.index("--only-agents") + 1].split(",")
        if data.get("agent_type") not in allowed:
            sys.exit(0)
    tool = data.get("tool_name", "")
    ti = data.get("tool_input", {}) or {}

    if tool in ("PowerShell", "Bash"):                # same allowlist for either shell tool
        cmd = " ".join(str(ti.get("command", "")).split())
        if blocked(cmd):
            decide("deny", "reviewer guard: test-harness / answer-key / earlier-review paths are off limits")
        m = PY_ALLOW.match(cmd)
        if m:
            script, args = m.group(1).lower(), m.group(2).lower()
            if "--report" in args or "--allow-remote" in args:
                decide("deny", "reviewer guard: --report/--allow-remote are not allowed (read-only, local only)")
            if script == "run_checks" and "--no-report" not in args:
                decide("deny", "reviewer guard: run_checks.py must be run with --no-report")
            decide("allow", f"reviewer guard: allow-listed read-only check ({script}.py)")
        if HASH_ALLOW.match(cmd):
            decide("allow", "reviewer guard: read-only hashing")
        decide("deny", "reviewer guard: command not on the read-only allowlist "
                       "(run_checks --no-report, review_consistency, verify_analysis, verify_database, Get-FileHash)")

    if tool in ("Read", "Grep", "Glob"):
        values = [str(ti.get(k, "")) for k in ("file_path", "path", "pattern", "glob")]
        if any(blocked(v) for v in values):
            decide("deny", "reviewer guard: answer keys, earlier reviews and the test harness are off limits")
        for k in ("file_path", "path"):
            if not allowed_path(str(ti.get(k, ""))):
                decide("deny", "reviewer guard: only the project folder and isolated review scenarios may be read")
        if tool == "Glob" and re.match(r"^[a-z]:[\\/]", str(ti.get("pattern", "")), re.I) and \
                not allowed_path(str(ti.get("pattern", "")).rsplit("/", 1)[0].rsplit("\\", 1)[0]):
            decide("deny", "reviewer guard: only the project folder and isolated review scenarios may be searched")
        decide("allow", "reviewer guard: read-only access to an allowed location")

    decide("deny", f"reviewer guard: tool {tool!r} is not available to the reviewer")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:                          # fail closed
        decide("deny", f"reviewer guard error ({type(exc).__name__}); denying by default")
