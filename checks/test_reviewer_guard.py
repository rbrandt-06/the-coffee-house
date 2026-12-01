"""
Tests for .claude/hooks/reviewer_guard.py (the reviewer's enforced permissions).

    .venv\\Scripts\\python.exe -m unittest checks.test_reviewer_guard -v

Runs the real hook script with PreToolUse JSON on stdin, exactly as Claude Code does.
The guard log is redirected to a temporary file so these tests leave no trace.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude" / "hooks" / "reviewer_guard.py"
SCEN = r"C:\Users\x\AppData\Local\Temp\claude\s\scratchpad\review\scenario_Q"
SECRET = r"C:\Users\x\AppData\Local\Temp\claude\s\scratchpad\review_secret\tamper_record_final.json"
PY = r".venv\Scripts\python.exe"


def decide(tool: str, tool_input: dict, agent: str | None = "reviewer", only: str | None = "reviewer") -> str:
    payload = {"tool_name": tool, "tool_input": tool_input}
    if agent:
        payload["agent_type"] = agent
    args = [sys.executable, str(GUARD)] + (["--only-agents", only] if only else [])
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, REVIEWER_GUARD_LOG=str(Path(tmp) / "log.jsonl"))
        out = subprocess.run(args, input=json.dumps(payload).encode(), capture_output=True, env=env).stdout.decode()
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else "none"


class GuardTests(unittest.TestCase):

    def test_allowlisted_read_only_commands(self):
        for cmd in (f"{PY} checks\\review_consistency.py --clean-dir {SCEN}\\cleaned --output-dir {SCEN}\\output",
                    f"{PY} checks\\verify_analysis.py ING01 ING02 --clean-dir \"{SCEN}\\cleaned\" --output-dir a",
                    f"{PY} checks\\verify_database.py --url sqlite:///C:/x/candidate.db --clean-dir a --output-dir b",
                    f"{PY} checks\\run_checks.py --no-report --clean-dir {SCEN}\\cleaned",
                    "Get-FileHash data\\raw\\menu_items.csv"):
            self.assertEqual(decide("PowerShell", {"command": cmd}), "allow", cmd)

    def test_writes_chaining_redirects_and_pipeline_scripts_denied(self):
        for cmd in (f"{PY} checks\\run_checks.py",                                   # would write a report
                    f"{PY} checks\\verify_analysis.py ING01 --report out.md",
                    f"{PY} checks\\verify_analysis.py ING01 > out.txt",
                    f"{PY} checks\\verify_analysis.py ING01 | Out-File x",
                    "Get-FileHash a; Get-FileHash b",
                    f"{PY} checks\\verify_database.py --url mysql+pymysql://u:p@h/db --allow-remote",
                    f"{PY} scripts\\clean_data.py --batch new_sales_01.csv",
                    f"{PY} scripts\\pipeline.py promote x --approved-by a --approval b",
                    f"{PY} -c \"open('x','w')\"",
                    "New-Item probe.txt", "Remove-Item data\\raw\\menu_items.csv", "git status"):
            self.assertEqual(decide("PowerShell", {"command": cmd}), "deny", cmd)

    def test_answer_key_earlier_reviews_and_harness_denied(self):
        self.assertEqual(decide("Read", {"file_path": SECRET}), "deny")
        self.assertEqual(decide("PowerShell", {"command": f"Get-FileHash {SECRET}"}), "deny")
        self.assertEqual(decide("Read", {"file_path": str(ROOT / "work" / "reviewer" / "README.md")}), "deny")
        self.assertEqual(decide("Read", {"file_path": str(ROOT / "checks" / "make_review_scenario.py")}), "deny")
        self.assertEqual(decide("Grep", {"pattern": "x", "path": str(ROOT / "work" / "reviewer")}), "deny")
        self.assertEqual(decide("Glob", {"pattern": "**/*", "path": SECRET.rsplit("\\", 1)[0]}), "deny")

    def test_reads_limited_to_project_and_review_scenarios(self):
        self.assertEqual(decide("Read", {"file_path": str(ROOT / "scripts" / "inventory_model.py")}), "allow")
        self.assertEqual(decide("Read", {"file_path": SCEN + r"\output\analysis_summary.json"}), "allow")
        self.assertEqual(decide("Read", {"file_path": r"C:\Users\x\.claude.json"}), "deny")
        self.assertEqual(decide("Read", {"file_path": "/home/someone/.ssh/id_rsa"}), "deny")   # absolute Unix path
        self.assertEqual(decide("Read", {"file_path": "~/.bashrc"}), "deny")
        self.assertEqual(decide("Read", {"file_path": "..\\other\\secret.txt"}), "deny")

    def test_other_tools_denied(self):
        for tool in ("Write", "Edit", "NotebookEdit", "WebFetch"):
            self.assertEqual(decide(tool, {"file_path": "x.txt"}), "deny", tool)

    def test_portable_shells_and_layouts(self):
        self.assertEqual(decide("Bash", {"command": ".venv/bin/python checks/verify_analysis.py ING01"}), "allow")
        self.assertEqual(decide("Bash", {"command": "sha256sum data/raw/menu_items.csv"}), "allow")
        self.assertEqual(decide("Bash", {"command": "rm -rf data"}), "deny")
        self.assertEqual(decide("Bash", {"command": ".venv/bin/python checks/verify_analysis.py ING01 && rm x"}), "deny")

    def test_only_the_reviewer_is_guarded(self):
        self.assertEqual(decide("PowerShell", {"command": "New-Item x"}, agent=None), "none")        # main agent
        self.assertEqual(decide("PowerShell", {"command": "New-Item x"}, agent="Explore"), "none")
        self.assertEqual(decide("PowerShell", {"command": "New-Item x"}, agent="reviewer"), "deny")

    def test_malformed_input_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, REVIEWER_GUARD_LOG=str(Path(tmp) / "log.jsonl"))
            out = subprocess.run([sys.executable, str(GUARD)], input=b"not json", capture_output=True,
                                 env=env).stdout.decode()
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main(verbosity=2)
