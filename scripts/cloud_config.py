"""
Load the cloud MySQL credentials from the project's .env file without ever displaying them.

* Reads ONLY the .env file (python-dotenv `dotenv_values`), never the process environment,
  so unrelated variables (e.g. Windows USERNAME) cannot be picked up by mistake.
* Accepts common variable names for each of the five values.
* `redact()` removes every credential value, host name and IP address from any text
  (error messages included) before it is printed.
Nothing in this module prints, logs or returns credential values to callers that print.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"

ALIASES = {
    "host": ("DB_HOST", "MYSQL_HOST", "DATABASE_HOST", "HOST"),
    "port": ("DB_PORT", "MYSQL_PORT", "DATABASE_PORT", "PORT"),
    "user": ("DB_USER", "DB_USERNAME", "MYSQL_USER", "DATABASE_USER", "USER", "USERNAME"),
    "password": ("DB_PASSWORD", "DB_PASS", "MYSQL_PASSWORD", "DATABASE_PASSWORD", "PASSWORD"),
    "database": ("DB_NAME", "DB_DATABASE", "MYSQL_DATABASE", "DATABASE_NAME", "DATABASE", "DB"),
}


class ConfigError(Exception):
    pass


@dataclass
class MySQLConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    names: dict          # role -> variable name used in .env (names only, no values)

    def __repr__(self) -> str:                         # never show values, even by accident
        return "MySQLConfig(<redacted>)"

    __str__ = __repr__

    def secrets(self) -> list[str]:
        return [v for v in (self.host, self.user, self.password, self.database, str(self.port)) if v]


def load_config(env_file: Path = ENV_FILE) -> MySQLConfig:
    if not env_file.exists():
        raise ConfigError(".env file not found in the project root")
    raw = {k.upper(): (v or "").strip() for k, v in dotenv_values(env_file).items()}
    found, names, missing = {}, {}, []
    for role, aliases in ALIASES.items():
        key = next((a for a in aliases if raw.get(a)), None)
        if key is None:
            missing.append(role)
        else:
            found[role], names[role] = raw[key], key
    if missing:
        raise ConfigError("missing value(s) in .env for: " + ", ".join(missing) +
                          f" (accepted names: " + "; ".join(f"{r}: {'/'.join(ALIASES[r][:3])}" for r in missing) + ")")
    try:
        port = int(found["port"])
    except ValueError:
        raise ConfigError("the port value in .env is not a whole number") from None
    return MySQLConfig(found["host"], port, found["user"], found["password"], found["database"], names)


IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\b", re.I)
HOST_RE = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\.[a-z]{2,}\b", re.I)


def redact(text: str, cfg: MySQLConfig | None = None) -> str:
    out = str(text)
    if cfg:
        for s in sorted(cfg.secrets(), key=len, reverse=True):
            if len(s) >= 2:
                out = out.replace(s, "[redacted]")
    out = IP_RE.sub("[redacted]", out)
    out = HOST_RE.sub("[redacted]", out)
    return out
