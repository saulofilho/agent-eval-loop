"""Pasta do projeto local: .agent-eval-loop/ com config.json e o banco."""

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
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class Project:
    root: Path          # pasta que contém .agent-eval-loop/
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
        store.migrate(conn)
        return conn


def init_project(root: Path, name: str | None = None) -> Project:
    """Cria .agent-eval-loop/ em root. Falha se já existir."""
    root = root.resolve()
    if not root.is_dir():
        raise Error(f"Pasta não encontrada: {root}")
    target = root / DIR_NAME
    if target.exists():
        raise Error(f"Já existe um projeto em {target}")

    project = Project(root=root, id=str(uuid.uuid4()), name=name or root.name)
    target.mkdir()
    # Os traces podem ter dados pessoais: a pasta inteira fica fora do git.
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
    """Procura .agent-eval-loop/ em start e nas pastas acima, como o git."""
    start = start.resolve()
    for folder in (start, *start.parents):
        candidate = folder / DIR_NAME / CONFIG_NAME
        if candidate.is_file():
            return _load(folder, candidate)
    raise Error(
        f"Nenhum projeto encontrado em {start} nem acima. Rode `agent-eval-loop init`."
    )


def _load(root: Path, config_path: Path) -> Project:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Error(f"Config ilegível em {config_path}: {exc}") from exc
    if config.get("format") != CONFIG_FORMAT:
        raise Error(f"Formato de config desconhecido em {config_path}: {config.get('format')!r}")
    try:
        return Project(root=root, id=config["project_id"], name=config["name"])
    except KeyError as exc:
        raise Error(f"Campo {exc} ausente em {config_path}") from exc
