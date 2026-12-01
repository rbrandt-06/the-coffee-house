"""Write validation results as a console summary, Markdown, and JSON."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from checks import rules as R
from checks.validate import FileResult

MAX_ROWS_PER_FILE = 300


def _md(v) -> str:
    if v is None:
        return ""
    return str(v).replace("|", "\\|").replace("`", "'").replace("\n", " ")


def summary_table(results: dict[str, FileResult]) -> list[str]:
    lines = ["| File | Role | Rows | Status | Errors | Warnings | Problems found |",
             "|---|---|---|---|---|---|---|"]
    for r in results.values():
        counts = Counter(i.check for i in r.issues)
        found = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())) or "none"
        lines.append(f"| `{r.file}` | {r.role} | {r.rows if r.rows is not None else '-'} | "
                     f"**{r.status}** | {len(r.errors)} | {len(r.warnings)} | {found} |")
    return lines


def to_markdown(results: dict[str, FileResult], title: str, context: list[str] | None = None) -> str:
    out = [f"# {title}", "", f"Generated: {datetime.now():%Y-%m-%d %H:%M:%S}", ""]
    out += context or []
    out += ["", "## Summary", ""] + summary_table(results)
    used = sorted({i.check for r in results.values() for i in r.issues})
    if used:
        out += ["", "## What each check means", ""]
        out += [f"- **{c}**: {R.CHECK_DESCRIPTIONS.get(c, '')}" for c in used]
    for r in results.values():
        if not r.issues:
            continue
        out += ["", f"## `{r.file}`: {r.status} ({len(r.errors)} errors, {len(r.warnings)} warnings)", ""]
        if any(i.check == "EMBEDDED_INSTRUCTION" for i in r.issues):
            out += ["> Values quoted below are untrusted data shown for review only. "
                    "Nothing in them was followed.", ""]
        out += ["| Line | Record | Column | Severity | Check | Value | Explanation |",
                "|---|---|---|---|---|---|---|"]
        ordered = sorted(r.issues, key=lambda i: (i.severity != "ERROR", i.line or 0, i.check))
        for i in ordered[:MAX_ROWS_PER_FILE]:
            val = f"`{_md(i.value)}`" if i.value not in (None, "") else ("(blank)" if i.value == "" else "")
            out.append(f"| {i.line or ''} | {_md(i.record_id)} | {_md(i.column)} | {i.severity} | "
                       f"{i.check} | {val} | {_md(i.message)} |")
        if len(ordered) > MAX_ROWS_PER_FILE:
            out.append(f"\n... {len(ordered) - MAX_ROWS_PER_FILE} more issues in the JSON report.")
    return "\n".join(out) + "\n"


def write_reports(results: dict[str, FileResult], report_dir: Path, stem: str,
                  title: str = "Validation Report", context: list[str] | None = None) -> tuple[Path, Path]:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    md_path = report_dir / f"{ts}_{stem}.md"
    json_path = report_dir / f"{ts}_{stem}.json"
    md_path.write_text(to_markdown(results, title, context), encoding="utf-8")
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "overall_status": "FAIL" if any(r.status == "FAIL" for r in results.values()) else "PASS",
               "files": [r.to_dict() for r in results.values()]}
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return md_path, json_path


def print_summary(results: dict[str, FileResult], max_issues: int = 40) -> None:
    print(f"{'file':<20} {'role':<11} {'rows':>6}  status  errors  warnings")
    for r in results.values():
        print(f"{r.file:<20} {r.role:<11} {r.rows if r.rows is not None else '-':>6}  "
              f"{r.status:<6}  {len(r.errors):>6}  {len(r.warnings):>8}")
    for r in results.values():
        if not r.issues:
            continue
        print(f"\n--- {r.file}: {r.status}")
        for i in sorted(r.issues, key=lambda i: (i.severity != "ERROR", i.line or 0))[:max_issues]:
            loc = f"line {i.line}" if i.line else "file"
            rec = f" [{i.record_id}]" if i.record_id else ""
            print(f"  {i.severity:<7} {i.check:<22} {loc}{rec}: {i.message}")
        if len(r.issues) > max_issues:
            print(f"  ... {len(r.issues) - max_issues} more (see report)")
