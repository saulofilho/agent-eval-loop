"""Local project folder: .agent-eval-loop/ with config.json and the database."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .errors import Error

DIR_NAME = ".agent-eval-loop"
CONFIG_NAME = "config.json"
DB_NAME = "loop.db"
CONFIG_FORMAT = 1


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class Project:
    root: Path          # folder that contains .agent-eval-loop/
    id: str
    name: str

    @property
    def dir(self) -> Path:
        return self.root / DIR_NAME

    @property
    def db_path(self) -> Path:
        return self.dir / DB_NAME

    def connect(self) -> sqlite3.Connection:
        conn = store.connect(self.db_path)
        try:
            store.migrate(conn)
        except BaseException:
            conn.close()  # e.g. a database from a newer version: don't leave it open
            raise
        return conn


def init_project(root: Path, name: str | None = None) -> Project:
    """Creates .agent-eval-loop/ in root. Fails if it already exists."""
    root = root.resolve()
    if not root.is_dir():
        raise Error(f"Folder not found: {root}")
    target = root / DIR_NAME
    if target.exists():
        raise Error(f"A project already exists at {target}")

    project = Project(root=root, id=str(uuid.uuid4()), name=name or root.name)
    target.mkdir()
    # Traces can hold personal data: the whole folder stays out of git.
    (target / ".gitignore").write_text("*\n", encoding="utf-8")
    config = {"format": CONFIG_FORMAT, "project_id": project.id, "name": project.name}
    (target / CONFIG_NAME).write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    with project.connect() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, created_at) VALUES (?, ?, ?)",
            (project.id, project.name, now()),
        )
    conn.close()
    return project


def find_project(start: Path) -> Project:
    """Looks for .agent-eval-loop/ in start and the folders above it, like git."""
    start = start.resolve()
    for folder in (start, *start.parents):
        candidate = folder / DIR_NAME / CONFIG_NAME
        if candidate.is_file():
            return _load(folder, candidate)
    raise Error(
        f"No project found in {start} or above. Run `agent-eval-loop init`."
    )


def _load(root: Path, config_path: Path) -> Project:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Error(f"Unreadable config at {config_path}: {exc}") from exc
    if config.get("format") != CONFIG_FORMAT:
        raise Error(f"Unknown config format at {config_path}: {config.get('format')!r}")
    try:
        return Project(root=root, id=config["project_id"], name=config["name"])
    except KeyError as exc:
        raise Error(f"Field {exc} missing from {config_path}") from exc
