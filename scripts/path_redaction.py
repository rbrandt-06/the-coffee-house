"""
Remove the personal Windows user name and absolute personal paths from files meant for GitHub.

    .venv\\Scripts\\python.exe scripts/path_redaction.py --check     # list files that still contain them (exit 1 if any)
    .venv\\Scripts\\python.exe scripts/path_redaction.py --apply     # redact in place; originals kept locally

Replacements (every separator style: C:\\Users\\x, C:/Users/x, C:\\\\Users\\\\x in JSON, /c%3A/Users/x in URLs):
    <home>\\the-coffee-house\\...  ->  <project>\\...
    <home>\\anything-else\\...     ->  <home>\\...       (e.g. temp folders used by sandbox tests)
Only the path prefix changes; file names, hashes, verdicts and figures are untouched.

--apply keeps each original, unchanged, under work/_unredacted_originals/ (git-ignored, local only) and writes
work/redaction/redaction_log.json (committed): file, SHA-256 before/after, number of replacements.
Files in scope = what git would commit (tracked + untracked, not ignored). .gz files are decompressed,
redacted and recompressed. Images cannot be text-redacted and are reported for a visual check.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT_CANDIDATES = [Path(r"C:\Program Files\Git\cmd\git.exe"), Path("git")]
ORIGINALS = ROOT / "work" / "_unredacted_originals"
LOG = ROOT / "work" / "redaction" / "redaction_log.json"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")

_SEP = r"(?:\\\\|\\|/|%2F|%5C)+"


def _pattern(user: str, project: str) -> re.Pattern:
    drive = r"(?:[A-Za-z](?::|%3A))?"
    return re.compile(rf"{drive}{_SEP}Users{_SEP}{re.escape(user)}(?![\w-])(?P<proj>{_SEP}{re.escape(project)}(?![\w-]))?",
                      re.IGNORECASE)


def redact_personal_paths(text: str, user: str | None = None, project: str = ROOT.name) -> tuple[str, int]:
    """Return (text with personal path prefixes replaced, number of replacements)."""
    user = user or Path.home().name
    rx = _pattern(user, project)
    return rx.subn(lambda m: "<project>" if m.group("proj") else "<home>", text)


def contains_personal_paths(text: str, user: str | None = None) -> bool:
    user = user or Path.home().name
    return bool(_pattern(user, ROOT.name).search(text)) or re.search(rf"(?i)(?<![\w-]){re.escape(user)}(?![\w-])", text) is not None


def files_for_github(root: Path = ROOT) -> list[str]:
    for git in GIT_CANDIDATES:
        try:
            out = subprocess.run([str(git), "ls-files", "--others", "--cached", "--exclude-standard"], cwd=root,
                                 capture_output=True, text=True, check=True).stdout
            return [l for l in out.splitlines() if l.strip()]
        except (OSError, subprocess.CalledProcessError):
            continue
    raise SystemExit("git not found; cannot tell which files are intended for GitHub")


def _read(path: Path) -> tuple[str, bool]:
    raw = path.read_bytes()
    gz = path.suffix == ".gz"
    return (gzip.decompress(raw) if gz else raw).decode("utf-8", errors="surrogateescape"), gz


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run(apply: bool, root: Path = ROOT) -> dict:
    user = Path.home().name
    hits, images, entries = [], [], []
    for rel in files_for_github(root):
        p = root / rel
        if rel.lower().endswith(IMAGE_EXT):
            images.append(rel)
            continue
        try:
            text, gz = _read(p)
        except (OSError, gzip.BadGzipFile):
            continue
        if not contains_personal_paths(text, user):
            continue
        new, n = redact_personal_paths(text, user)
        leftover = contains_personal_paths(new, user)
        hits.append({"file": rel, "replacements": n, "user_name_still_present": leftover})
        if apply and n:
            before = p.read_bytes()
            keep = ORIGINALS / rel
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists():                       # never overwrite the first original
                shutil.copy2(p, keep)
            data = new.encode("utf-8", errors="surrogateescape")
            p.write_bytes(gzip.compress(data, mtime=0) if gz else data)
            entries.append({"file": rel, "sha256_before": _sha(before), "sha256_after": _sha(p.read_bytes()),
                            "replacements": n})
    if apply and entries:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {"runs": []}
        log["runs"].append({"time": datetime.now().isoformat(timespec="seconds"),
                            "rule": "personal path prefix -> <project> (this project) or <home> (elsewhere)",
                            "originals_kept_locally_in": ORIGINALS.relative_to(root).as_posix() + "/ (git-ignored)",
                            "files": entries})
        LOG.write_text(json.dumps(log, indent=2), encoding="utf-8")
    return {"files_with_personal_paths": hits, "images_not_text_scannable": images}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    res = run(apply=a.apply, root=ROOT)
    hits = res["files_with_personal_paths"]
    for h in hits:
        print(f"{'redacted' if a.apply else 'found'}: {h['file']} ({h['replacements']} path(s))"
              + ("  ** user name still present (not as a path) **" if h["user_name_still_present"] else ""))
    print(f"{len(hits)} file(s) {'redacted' if a.apply else 'contain personal paths'}; "
          f"{len(res['images_not_text_scannable'])} image(s) need a visual check")
    if a.apply:
        left = run(apply=False, root=ROOT)["files_with_personal_paths"]
        print(f"after redaction: {len(left)} file(s) still contain the user name")
        return 1 if left else 0
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
