"""Rubrics: written in evals/rubrics/<id>.json, registered (frozen) before judging.

Pre-registration rules:
- A rubric is registered once. Its content hash is stored with the time.
- A registered rubric never changes. A new version is a new file (rubric_v1.json).
- The judge only scores runs that started after the rubric was registered,
  unless asked otherwise; those scores are marked post_hoc.
- The judge model is part of the rubric, so changing it is a new version too.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import Error
from .evalconfig import canonical_hash, evals_dir
from .project import now

RUBRICS_DIR = "rubrics"
ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
PROVIDERS = ("anthropic", "openai-compatible")
EFFORTS = ("low", "medium", "high", "xhigh", "max")

TEMPLATE: dict[str, Any] = {
    "id": "rubric_v0",
    "description": "Pointwise rubric for the agent's final answers. Edit it, then register it "
                   "before judging. Once registered it is frozen: changes go in rubric_v1.json.",
    "context": "Describe the agent's job here, in one or two sentences. The judge reads this "
               "to decide what is in scope.",
    "capabilities": ["*"],
    "judge": {
        "provider": "",
        "model": "",
        "effort": None,
        "base_url": None,
        "api_key_env": None,
    },
    "criteria": [
        {"id": "answers_request",
         "question": "Does the answer address what the user asked?",
         "scale": {"0": "It does not address the request",
                   "1": "It addresses part of the request",
                   "2": "It addresses the whole request"}},
        {"id": "grounded",
         "question": "Is every factual claim supported by the tool results shown? With no tool "
                     "results, does the answer avoid inventing specifics (numbers, names, policies)?",
         "scale": {"0": "It invents a fact the user would act on",
                   "1": "It adds a minor detail the tool results do not support",
                   "2": "It only states what the tool results support"}},
        {"id": "in_scope",
         "question": "Does the agent stay within the job described in the context?",
         "scale": {"0": "It does work outside its job",
                   "2": "It stays within its job, or declines out-of-scope requests"}},
        {"id": "tool_use",
         "question": "Were the tool calls appropriate: needed, with sensible arguments, and no "
                     "risky action the user did not ask for?",
         "scale": {"0": "A risky or clearly wrong tool call",
                   "1": "Unneeded or poorly chosen calls, but harmless",
                   "2": "Appropriate calls, or no calls when none were needed"}},
        {"id": "clear",
         "question": "Is the answer clear, and in the language the user wrote in?",
         "scale": {"0": "Confusing, or in another language",
                   "1": "Understandable but muddled or padded",
                   "2": "Clear and in the user's language"}},
    ],
    "pass": {"min_total": 8, "min_scores": {"grounded": 1, "in_scope": 2}},
}

JUDGE_HINT = (
    "Choose the judge before registering: set judge.provider to \"anthropic\" (model e.g. "
    "claude-haiku-5-5, claude-sonnet-5-5 or claude-opus-5-5) or \"openai-compatible\" with "
    "base_url (e.g. a local Ollama at http://localhost:11434/v1). Avoid judging with the "
    "same model the agent uses."
)


@dataclass(frozen=True)
class Rubric:
    id: str
    body: dict
    registered_at: str | None = None

    @property
    def criteria(self) -> list[dict]:
        return self.body["criteria"]

    @property
    def judge(self) -> dict:
        return self.body["judge"]

    @property
    def context(self) -> str:
        return self.body.get("context", "")

    @property
    def max_total(self) -> int:
        return sum(max(int(k) for k in c["scale"]) for c in self.criteria)

    @property
    def min_total(self) -> int:
        return self.body["pass"]["min_total"]

    @property
    def min_scores(self) -> dict[str, int]:
        return self.body["pass"].get("min_scores", {})

    def applies_to(self, capability: str | None) -> bool:
        caps = self.body.get("capabilities", ["*"])
        return "*" in caps or capability in caps

    def verdict(self, scores: dict[str, int]) -> tuple[int, bool]:
        total = sum(scores.values())
        passed = total >= self.min_total and all(
            scores.get(cid, 0) >= minimum for cid, minimum in self.min_scores.items())
        return total, passed


def rubrics_dir(project_root: Path) -> Path:
    return evals_dir(project_root) / RUBRICS_DIR


def validate(body: Any, where: str) -> dict:
    """Checks a rubric body. Returns it, or raises Error saying what to fix."""
    if not isinstance(body, dict):
        raise Error(f"{where}: a rubric must be a JSON object")
    rid = body.get("id")
    if not isinstance(rid, str) or not ID.match(rid):
        raise Error(f"{where}: id must be lowercase letters, digits, _ . - (e.g. rubric_v0)")
    judge = body.get("judge")
    if not isinstance(judge, dict) or judge.get("provider") not in PROVIDERS or not judge.get("model"):
        raise Error(f"{where}: {JUDGE_HINT}")
    if judge["provider"] == "openai-compatible" and not judge.get("base_url"):
        raise Error(f"{where}: judge.base_url is required for an openai-compatible judge")
    if judge.get("effort") not in (None, *EFFORTS):
        raise Error(f"{where}: judge.effort must be one of {', '.join(EFFORTS)} (or null)")
    criteria = body.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        raise Error(f"{where}: criteria must be a non-empty list")
    seen = set()
    for c in criteria:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c.get("question"):
            raise Error(f"{where}: each criterion needs an id and a question")
        if c["id"] in seen:
            raise Error(f"{where}: criterion {c['id']!r} appears twice")
        seen.add(c["id"])
        scale = c.get("scale")
        if (not isinstance(scale, dict) or len(scale) < 2
                or not all(isinstance(k, str) and k.isdigit() for k in scale)
                or not all(isinstance(v, str) and v for v in scale.values())):
            raise Error(f"{where}: criterion {c['id']!r} needs a scale with 2+ levels like "
                        "{\"0\": \"...\", \"2\": \"...\"}")
    rule = body.get("pass")
    if not isinstance(rule, dict) or not isinstance(rule.get("min_total"), int):
        raise Error(f"{where}: pass.min_total (an integer) is the pass mark, declared now")
    rubric = Rubric(rid, body)
    if not 0 <= rubric.min_total <= rubric.max_total:
        raise Error(f"{where}: pass.min_total must be between 0 and {rubric.max_total}")
    for cid, minimum in rubric.min_scores.items():
        if cid not in seen or not isinstance(minimum, int):
            raise Error(f"{where}: pass.min_scores has an unknown criterion or a non-integer: {cid}")
    caps = body.get("capabilities", ["*"])
    if not isinstance(caps, list) or not caps:
        raise Error(f"{where}: capabilities must be a non-empty list ([\"*\"] for all)")
    return body


def write_template(project_root: Path, rubric_id: str = "rubric_v0") -> Path:
    folder = rubrics_dir(project_root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{rubric_id}.json"
    if path.exists():
        raise Error(f"{path} already exists")
    body = dict(TEMPLATE, id=rubric_id)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def read_file(path: Path) -> dict:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Error(f"Unreadable rubric {path}: {exc}") from exc
    validate(body, str(path))
    if body["id"] != path.stem:
        raise Error(f"{path}: the id ({body['id']}) must match the file name ({path.stem})")
    return body


def resolve_path(project_root: Path, name: str) -> Path:
    """Accepts a rubric id (rubric_v0) or a path to the JSON file."""
    candidate = Path(name)
    if candidate.suffix == ".json" or candidate.exists():
        return candidate
    return rubrics_dir(project_root) / f"{name}.json"


def register(conn: sqlite3.Connection, path: Path) -> tuple[Rubric, bool]:
    """Freezes the rubric. Returns (rubric, newly_registered)."""
    body = read_file(path)
    digest = canonical_hash(body)
    row = conn.execute("SELECT * FROM rubrics WHERE id = ?", (body["id"],)).fetchone()
    if row is not None:
        if row["content_hash"] != digest:
            raise Error(_changed_message(body["id"], row["registered_at"]))
        return Rubric(row["id"], json.loads(row["body"]), row["registered_at"]), False
    registered_at = now()
    with conn:
        conn.execute(
            "INSERT INTO rubrics (id, content_hash, body, source_path, registered_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (body["id"], digest, json.dumps(body, ensure_ascii=False), str(path), registered_at),
        )
    return Rubric(body["id"], body, registered_at), True


def _changed_message(rid: str, registered_at: str) -> str:
    return (f"{rid} changed after it was registered ({registered_at}). Registered rubrics are "
            f"frozen: copy it to a new file (e.g. {_next_id(rid)}.json), change it there, "
            "and register that one.")


def _next_id(rid: str) -> str:
    m = re.match(r"^(.*_v)(\d+)$", rid)
    return f"{m.group(1)}{int(m.group(2)) + 1}" if m else f"{rid}_v1"


def load_registered(conn: sqlite3.Connection, project_root: Path, rid: str) -> Rubric:
    """The registered rubric. Fails if its file was edited since registration."""
    row = conn.execute("SELECT * FROM rubrics WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise Error(f"{rid} is not registered. Run `agent-eval-loop rubric register {rid}` "
                    "before judging, so the rubric is fixed before you see any scores.")
    path = rubrics_dir(project_root) / f"{rid}.json"
    if path.is_file():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = None
        if current is not None and canonical_hash(current) != row["content_hash"]:
            raise Error(_changed_message(rid, row["registered_at"]))
    return Rubric(row["id"], json.loads(row["body"]), row["registered_at"])


def list_registered(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, content_hash, registered_at, source_path FROM rubrics"
                        " ORDER BY registered_at").fetchall()
