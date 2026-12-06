"""Reading traces for the CLI: run list and span tree."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from .errors import Error

PREVIEW = 80


def _dt(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def duration(start: str | None, end: str | None) -> str:
    a, b = _dt(start), _dt(end)
    if not a or not b:
        return "—"
    secs = (b - a).total_seconds()
    return f"{secs * 1000:.0f}ms" if secs < 1 else f"{secs:.1f}s"


def preview(raw: str | None, width: int = PREVIEW) -> str:
    """First useful line of a JSON value, cut at `width`."""
    if raw is None:
        return ""
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def list_runs(conn: sqlite3.Connection, *, limit: int = 20, status: str | None = None) -> list[sqlite3.Row]:
    sql = ("SELECT r.*, (SELECT COUNT(*) FROM spans s WHERE s.run_id = r.id) AS span_count,"
           " (SELECT SUM(COALESCE(tokens_in, 0) + COALESCE(tokens_out, 0)) FROM spans s"
           "  WHERE s.run_id = r.id) AS tokens"
           " FROM runs r")
    args: list = []
    if status:
        sql += " WHERE r.status = ?"
        args.append(status)
    sql += " ORDER BY r.started_at DESC LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def find_run(conn: sqlite3.Connection, prefix: str) -> sqlite3.Row:
    prefix = prefix.strip().lower()
    if not prefix:
        raise Error("Give the run id (or its first characters)")
    rows = conn.execute(
        "SELECT * FROM runs WHERE id LIKE ? ESCAPE '\\' LIMIT 2",
        (prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",),
    ).fetchall()
    if not rows:
        raise Error(f"No run starts with {prefix!r}")
    if len(rows) > 1:
        raise Error(f"More than one run starts with {prefix!r}; use more characters")
    return rows[0]


def format_runs(rows: list[sqlite3.Row]) -> str:
    if not rows:
        return "No runs recorded yet."
    lines = [f"{'ID':<10}{'STATUS':<8}{'STARTED':<21}{'DURATION':>9}{'SPANS':>7}{'TOKENS':>8}  NAME"]
    for r in rows:
        started = (r["started_at"] or "")[:19].replace("T", " ")
        tokens = r["tokens"] if r["tokens"] else "—"
        lines.append(
            f"{r['id'][:8]:<10}{r['status']:<8}{started:<21}"
            f"{duration(r['started_at'], r['ended_at']):>9}{r['span_count']:>7}{tokens!s:>8}  {r['name']}"
        )
    return "\n".join(lines)


def _span_line(s: sqlite3.Row) -> str:
    parts = [f"{s['kind']:<5}", s["name"]]
    if s["model"]:
        parts.append(f"({s['model']})")
    if s["tokens_in"] is not None or s["tokens_out"] is not None:
        parts.append(f"{s['tokens_in'] or 0}→{s['tokens_out'] or 0} tok")
    parts.append(duration(s["started_at"], s["ended_at"]))
    if s["error"]:
        parts.append(f"ERROR: {preview(json.dumps(s['error']), 60)}")
    return "  ".join(parts)


def format_run(conn: sqlite3.Connection, run: sqlite3.Row, *, full: bool = False) -> str:
    spans = conn.execute(
        "SELECT * FROM spans WHERE run_id = ? ORDER BY started_at, rowid", (run["id"],)
    ).fetchall()
    ids = {s["id"] for s in spans}
    children: dict[str | None, list[sqlite3.Row]] = {}
    for s in spans:
        parent = s["parent_id"] if s["parent_id"] in ids else None  # missing parent: becomes a root
        children.setdefault(parent, []).append(s)

    lines = [
        f"run {run['id']}",
        f"  name:     {run['name']}",
        f"  status:   {run['status']}   source: {run['source']}   "
        f"duration: {duration(run['started_at'], run['ended_at'])}",
        f"  started:  {run['started_at']}",
    ]
    if run["capability"]:
        lines.append(f"  capability: {run['capability']}")
    if run["conversation_id"]:
        lines.append(f"  conversation: {run['conversation_id']}")
    if run["intent"]:
        lines.append(f"  intent:   {preview(json.dumps(run['intent']), 100)}")
    if run["output"]:
        lines.append(f"  delivered: {preview(run['output'], 100)}")
    if run["metadata"]:
        lines.append(f"  metadata: {preview(run['metadata'], 100)}")
    lines.append(f"  spans:    {len(spans)}")

    def detail(prefix: str, s: sqlite3.Row) -> None:
        for label, key in (("input", "input"), ("output", "output")):
            if not s[key]:
                continue
            if full:
                body = json.dumps(json.loads(s[key]), ensure_ascii=False, indent=2)
                for i, text in enumerate(body.splitlines()):
                    lines.append(f"{prefix}{label + ':' if i == 0 else '':<9}{text}")
            else:
                lines.append(f"{prefix}{label + ':':<9}{preview(s[key])}")

    def walk(parent: str | None, prefix: str) -> None:
        items = children.get(parent, [])
        for i, s in enumerate(items):
            last = i == len(items) - 1
            lines.append(f"{prefix}{'└─ ' if last else '├─ '}{_span_line(s)}")
            inner = prefix + ("   " if last else "│  ")
            detail(inner + ("   " if not children.get(s["id"]) else "│  "), s)
            walk(s["id"], inner)

    if spans:
        lines.append("")
        walk(None, "  ")
    return "\n".join(lines)
