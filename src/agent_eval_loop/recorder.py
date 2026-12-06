"""Writes runs and spans to the database. Used by the SDK and the OTLP receiver.

One connection per Recorder, guarded by a lock: the SDK can be called from many
threads, and the receiver handles each request in its own thread.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from datetime import datetime, timezone
from typing import Any

from . import store
from .project import Project, now
from .redact import redact

MAX_STRING = 32_000


def ns_to_iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).isoformat(timespec="microseconds")


def jsonable(value: Any, depth: int = 0) -> Any:
    """Turns any value into something json.dumps accepts, without ever failing."""
    if depth > 20:
        return "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            return value[:MAX_STRING] + f"…[+{len(value) - MAX_STRING} chars]"
        return value
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, dict):
        return {str(k): jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v, depth + 1) for v in value]
    dump = getattr(value, "model_dump", None)  # pydantic (OpenAI and Anthropic SDKs)
    if callable(dump):
        try:
            return jsonable(dump(mode="json"), depth + 1)
        except Exception:
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return jsonable(dataclasses.asdict(value), depth + 1)
    try:
        return jsonable(repr(value), depth + 1)
    except Exception:
        return f"<{type(value).__name__}>"


@dataclasses.dataclass
class SpanRecord:
    id: str
    run_id: str
    kind: str
    name: str
    started_at: str
    parent_id: str | None = None
    model: str | None = None
    input: Any = None
    output: Any = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    error: str | None = None
    attributes: dict | None = None
    ended_at: str | None = None


class Recorder:
    def __init__(self, project: Project, *, redact_data: bool = True):
        self.project = project
        self.redact_data = redact_data
        self._lock = threading.Lock()
        self._conn = store.connect(project.db_path, check_same_thread=False)
        store.migrate(self._conn)

    def _json(self, value: Any) -> str | None:
        if value is None:
            return None
        value = jsonable(value)
        if self.redact_data:
            value = redact(value)
        return json.dumps(value, ensure_ascii=False)

    def _text(self, value: str | None) -> str | None:
        if value is None:
            return None
        value = jsonable(value)
        return redact(value) if self.redact_data else value

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- runs -----------------------------------------------------------

    def start_run(self, *, id: str, name: str, source: str = "sdk", intent: str | None = None,
                  conversation_id: str | None = None, capability: str | None = None,
                  metadata: dict | None = None, started_at: str | None = None,
                  experiment_id: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO runs (id, project_id, name, source, capability, intent,"
                " conversation_id, metadata, started_at, experiment_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (id, self.project.id, name, source, capability, self._text(intent),
                 conversation_id, self._json(metadata), started_at or now(), experiment_id),
            )

    def finish_run(self, id: str, *, status: str, output: Any = None,
                   metadata: dict | None = None, ended_at: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE runs SET status = ?, output = COALESCE(?, output),"
                " metadata = COALESCE(?, metadata), ended_at = ? WHERE id = ?",
                (status, self._json(output), self._json(metadata), ended_at or now(), id),
            )

    def touch_otlp_run(self, *, id: str, name: str, is_root: bool, started_at: str,
                       ended_at: str | None, error: bool,
                       conversation_id: str | None = None, source: str = "otlp") -> None:
        """Creates or updates the run of an OTel trace (id = trace id) as each span arrives."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO runs (id, project_id, name, source, status, conversation_id,"
                " started_at, ended_at) VALUES (?, ?, ?, ?, 'ok', ?, ?, ?)"
                " ON CONFLICT(id) DO NOTHING",
                (id, self.project.id, name, source, conversation_id, started_at, ended_at),
            )
            self._conn.execute(
                "UPDATE runs SET"
                " name = CASE WHEN ? THEN ? ELSE name END,"
                " started_at = MIN(started_at, ?),"
                " ended_at = CASE WHEN ended_at IS NULL OR ? > ended_at THEN ? ELSE ended_at END,"
                " status = CASE WHEN ? THEN 'error' ELSE status END,"
                " conversation_id = COALESCE(conversation_id, ?)"
                " WHERE id = ?",
                (is_root, name, started_at, ended_at, ended_at, error, conversation_id, id),
            )

    # --- spans -----------------------------------------------------------

    def add_span(self, span: SpanRecord) -> bool:
        """Stores the span. Returns False if it already existed (OTLP resend)."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO spans (id, run_id, parent_id, kind, name, model, input, output,"
                " tokens_in, tokens_out, error, attributes, started_at, ended_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO NOTHING",
                (span.id, span.run_id, span.parent_id, span.kind, span.name, span.model,
                 self._json(span.input), self._json(span.output), span.tokens_in,
                 span.tokens_out, self._text(span.error), self._json(span.attributes),
                 span.started_at, span.ended_at),
            )
            return cur.rowcount == 1
