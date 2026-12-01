"""
Read-only cloud MySQL connection test. Prints NO credentials, host names, IP addresses or user names.

    .venv\\Scripts\\python.exe scripts/cloud_connection_test.py

Runs only:  SELECT USER(), DATABASE()   (plus VERSION() and the session's TLS cipher)
It compares the results with the configured values internally and reports yes/no.
It creates nothing, writes nothing and changes nothing on the server.
Exit code 0 = connected and verified; 1 = failed (reason printed, redacted).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.cloud_config import ConfigError, load_config, redact  # noqa: E402

ERROR_HINTS = {
    1045: "access denied: check the user name / password in .env",
    1044: "access denied to this database for this user",
    1049: "unknown database: check the database name in .env",
    2003: "cannot reach the server: check host / port, network, VPN or firewall",
    2005: "unknown server host: check the host value in .env",
    2013: "connection lost during handshake: the server may require TLS, or a network issue",
    3159: "the server requires a secure (TLS) connection",
}


def main() -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"CONFIG: {exc}")
        return 1
    print("CONFIG: all five values found in .env (host, port, user, password, database); values not shown")

    import pymysql
    try:
        conn = pymysql.connect(host=cfg.host, port=cfg.port, user=cfg.user, password=cfg.password,
                               database=cfg.database, connect_timeout=15, read_timeout=15, write_timeout=15,
                               autocommit=True, charset="utf8mb4")
    except pymysql.err.MySQLError as exc:
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        print(f"CONNECTION: FAILED ({type(exc).__name__}{f', MySQL error {code}' if code else ''})")
        print(f"  hint: {ERROR_HINTS.get(code, 'see the redacted message below')}")
        print(f"  message: {redact(exc.args[-1] if exc.args else exc, cfg)}")
        return 1
    except Exception as exc:  # e.g. DNS / socket errors
        print(f"CONNECTION: FAILED ({type(exc).__name__})")
        print(f"  message: {redact(exc, cfg)}")
        return 1

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT USER(), DATABASE(), VERSION()")
            user_host, db, version = cur.fetchone()
            cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
            row = cur.fetchone()
            cipher = row[1] if row else ""
    finally:
        conn.close()

    login_user = str(user_host).split("@", 1)[0]
    print("CONNECTION: SUCCESS")
    print(f"  SELECT USER():      returned a value; matches the configured user: "
          f"{'yes' if login_user == cfg.user else 'NO'}")
    print(f"  SELECT DATABASE():  returned a value; matches the configured database: "
          f"{'yes' if db == cfg.database else 'NO'}")
    print(f"  server version:     {redact(version, cfg)}")
    print(f"  encrypted (TLS):    {'yes' if cipher else 'NO - connection is not encrypted'}")
    print("  changes made:       none (read-only SELECT statements only)")
    return 0 if login_user == cfg.user and db == cfg.database else 1


if __name__ == "__main__":
    sys.exit(main())
