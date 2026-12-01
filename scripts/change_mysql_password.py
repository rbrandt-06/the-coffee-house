"""
Change YOUR cloud MySQL password yourself (run it in your own terminal; it is never run by the assistant).

    .venv\\Scripts\\python.exe scripts\\change_mysql_password.py            # change the password
    .venv\\Scripts\\python.exe scripts\\change_mysql_password.py --dry-run  # check everything, change nothing

Security:
* The current credentials are read from .env; nothing is ever printed.
* The new password is typed at hidden prompts (getpass), twice. It never appears on screen,
  in shell history, in command arguments or in logs.
* Refuses to run without an interactive terminal (so it cannot be run by an automated agent).
* Asks you to type CHANGE before changing anything, then verifies the new password by logging in again.
* Optionally updates the password line in .env (only that line, same variable name).
"""

from __future__ import annotations

import argparse
import getpass
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.cloud_config import ENV_FILE, ConfigError, load_config, redact  # noqa: E402


def strength_problems(pw: str, cfg) -> list[str]:
    problems = []
    if len(pw) < 12:
        problems.append("at least 12 characters")
    if not re.search(r"[a-z]", pw) or not re.search(r"[A-Z]", pw):
        problems.append("both upper- and lower-case letters")
    if not re.search(r"\d", pw):
        problems.append("at least one digit")
    if not re.search(r"[^A-Za-z0-9]", pw):
        problems.append("at least one symbol")
    if pw == cfg.password:
        problems.append("different from the current password")
    if cfg.user.lower() in pw.lower():
        problems.append("must not contain the user name")
    if any(c in pw for c in "\r\n"):
        problems.append("no line breaks")
    return problems


def connect(cfg, password: str):
    import pymysql
    return pymysql.connect(host=cfg.host, port=cfg.port, user=cfg.user, password=password, database=cfg.database,
                           connect_timeout=15, read_timeout=15, write_timeout=15, autocommit=True)


def update_env(var: str, new_pw: str) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
    quoted = "'" + new_pw + "'" if "'" not in new_pw else '"' + new_pw.replace("\\", "\\\\").replace('"', '\\"') + '"'
    pat = re.compile(rf"^\s*(export\s+)?{re.escape(var)}\s*=", re.I)
    done = False
    for i, line in enumerate(lines):
        if pat.match(line):
            lines[i] = f"{var}={quoted}\n"
            done = True
            break
    if not done:
        raise RuntimeError("password line not found in .env")
    tmp = ENV_FILE.with_name(".env.tmp-update")
    tmp.write_text("".join(lines), encoding="utf-8")
    tmp.replace(ENV_FILE)


def main() -> int:
    ap = argparse.ArgumentParser(description="Change your own cloud MySQL password securely.")
    ap.add_argument("--dry-run", action="store_true", help="check config, connection and prompts; change nothing")
    args = ap.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Refusing to run: this tool must be run by you in an interactive terminal.")
        return 2
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"CONFIG: {exc}")
        return 1
    try:
        connect(cfg, cfg.password).close()
    except Exception as exc:
        print(f"Cannot log in with the current .env password ({type(exc).__name__}): {redact(exc, cfg)}")
        return 1
    print("Logged in with the current password from .env (nothing displayed).")

    new = getpass.getpass("New password (hidden): ")
    if new != getpass.getpass("Repeat new password (hidden): "):
        print("The two entries do not match. Nothing changed.")
        return 1
    problems = strength_problems(new, cfg)
    if problems:
        print("Password not accepted. It needs: " + "; ".join(problems) + ". Nothing changed.")
        return 1
    if args.dry_run:
        print("DRY RUN: the new password meets the rules and the connection works. Nothing changed.")
        return 0
    if input("Type CHANGE to change the password on the server now: ").strip() != "CHANGE":
        print("Cancelled. Nothing changed.")
        return 1

    import pymysql
    conn = connect(cfg, cfg.password)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute("ALTER USER CURRENT_USER() IDENTIFIED BY %s", (new,))
            except pymysql.err.MySQLError as exc:
                code = exc.args[0] if exc.args else None
                if code == 3892:           # server requires the current password (password_require_current)
                    cur.execute("ALTER USER CURRENT_USER() IDENTIFIED BY %s REPLACE %s", (new, cfg.password))
                elif code in (1227, 1064):  # no ALTER USER privilege/syntax: fall back to SET PASSWORD
                    cur.execute("SET PASSWORD = %s", (new,))
                else:
                    raise
    except Exception as exc:
        print(f"Password NOT changed ({type(exc).__name__}): {redact(exc, cfg)}")
        return 1
    finally:
        conn.close()

    try:
        connect(cfg, new).close()
    except Exception as exc:
        print(f"WARNING: the change was sent but logging in with the new password failed ({type(exc).__name__}). "
              "Do not update .env yet; contact your professor if you cannot log in.")
        return 1
    print("Password changed on the server and verified by logging in with the new password.")

    if input(f"Update the {cfg.names['password']} line in .env with the new password now? [y/N]: ").strip().lower() == "y":
        try:
            update_env(cfg.names["password"], new)
            load_config()
            print(".env updated (only the password line). Run scripts\\cloud_connection_test.py to confirm.")
        except Exception as exc:
            print(f"Could not update .env automatically ({type(exc).__name__}). Edit the "
                  f"{cfg.names['password']} line yourself, then run scripts\\cloud_connection_test.py.")
    else:
        print(f"Remember to edit the {cfg.names['password']} line in .env yourself, "
              "then run scripts\\cloud_connection_test.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
