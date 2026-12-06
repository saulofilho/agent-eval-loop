"""Project SQLite database: connection and migrations."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

from .errors import Error

TABLES = ("projects", "runs", "spans", "scores", "datasets", "dataset_cases", "experiments")


def _migrations() -> list[tuple[int, str]]:
    """schema/NNN_*.sql files in order. The number is the version the file creates."""
    found = []
    for item in resources.files("agent_eval_loop").joinpath("schema").iterdir():
        if item.name.endswith(".sql"):
            found.append((int(item.name.split("_", 1)[0]), item.read_text(encoding="utf-8")))
    return sorted(found)


def latest_version() -> int:
    migrations = _migrations()
    return migrations[-1][0] if migrations else 0


def connect(path: Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=check_same_thread, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    """Applies pending migrations, each in its own transaction. Returns the final version."""
    current = schema_version(conn)
    latest = latest_version()
    if current > latest:
        raise Error(
            f"The database is at schema version {current}, newer than this "
            f"installation ({latest}). Upgrade agent-eval-loop."
        )
    for version, sql in _migrations():
        if version <= current:
            continue
        # executescript COMMITs first; the explicit BEGIN keeps the migration atomic.
        try:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise Error(f"Migration {version} failed: {exc}") from exc
        current = version
    return current


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
