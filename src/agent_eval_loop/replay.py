"""compare-models: replay recorded LLM calls on other models.

The recorded input of each call (system prompt + messages) is sent unchanged
to every model listed in evals/models.json. What comes back is compared on
latency, tokens, cost and, with --judge, on the rubric: the judge scores the
replayed answer of a run's final LLM call the same way it scores the
delivered answer (same request, same tool calls, blind to the model).

Limits, said plainly in the report:
- Tool calls are not executed again. Messages that carry tool calls or tool
  results are flattened to text, and those calls are marked approximate.
- By default only each run's final call is replayed (the one that produced
  the answer), because only that one can be judged. --all-calls replays
  every call, for cost and latency only.
- Each replayed call is a paid call on a hosted model. --limit caps it.

Models and prices are yours to fill in: nothing is assumed.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .checks import load_run
from .errors import Error
from .evalconfig import evals_dir
from .project import now

MODELS_FILE = "models.json"
TEMPLATE = {
    "version": 1,
    "models": {
        "local": {"provider": "openai-compatible", "base_url": "http://localhost:11434/v1",
                  "model": "", "api_key_env": None, "max_tokens": 4096,
                  "price": {"input_per_mtok": 0, "output_per_mtok": 0}},
        "claude": {"provider": "anthropic", "model": "", "max_tokens": 16000, "price": None},
    },
    "prices": {},
}
PROVIDERS = ("anthropic", "openai-compatible")


# --- config -------------------------------------------------------------------------


def models_path(project_root: Path) -> Path:
    return evals_dir(project_root) / MODELS_FILE


def write_template(project_root: Path) -> Path:
    path = models_path(project_root)
    if path.exists():
        raise Error(f"{path} already exists")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(TEMPLATE, indent=2) + "\n", encoding="utf-8")
    return path


def load_models(project_root: Path) -> dict:
    path = models_path(project_root)
    if not path.is_file():
        raise Error(f"No {path}: run `agent-eval-loop compare-models --init` and fill in the models")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise Error(f"{path}: invalid JSON ({exc})") from exc
    for key, m in (data.get("models") or {}).items():
        if m.get("provider") not in PROVIDERS:
            raise Error(f"{path}: models.{key}.provider must be one of {', '.join(PROVIDERS)}")
        if not m.get("model"):
            raise Error(f"{path}: models.{key}.model is empty. Pick the model yourself.")
        if m["provider"] == "openai-compatible" and not m.get("base_url"):
            raise Error(f"{path}: models.{key}.base_url is needed for openai-compatible")
    return data


def cost(price: dict | None, tokens_in: int | None, tokens_out: int | None) -> float | None:
    if not price or tokens_in is None or tokens_out is None:
        return None
    return (tokens_in * price.get("input_per_mtok", 0) + tokens_out * price.get("output_per_mtok", 0)) / 1e6


# --- recorded input → chat messages -----------------------------------------------------


def _text_of(content: Any) -> tuple[str, bool]:
    """Text of a message content; True when something that is not text was flattened."""
    if content is None:
        return "", False
    if isinstance(content, str):
        return content, False
    if isinstance(content, list):
        texts, approx = [], False
        for part in content:
            if isinstance(part, dict) and part.get("type") in ("text", "input_text", "output_text"):
                texts.append(str(part.get("text", part.get("content", ""))))
            elif isinstance(part, str):
                texts.append(part)
            else:
                texts.append(f"[{json.dumps(part, ensure_ascii=False)[:2000]}]")
                approx = True
        return "\n".join(texts), approx
    return json.dumps(content, ensure_ascii=False), True


def to_chat(recorded: Any) -> tuple[str | None, list[dict], bool]:
    """(system, messages, approximate) from what an llm span stored as input."""
    system_parts: list[str] = []
    approx = False
    if isinstance(recorded, str):
        return None, [{"role": "user", "content": recorded}], False
    if isinstance(recorded, dict):
        if "instructions" in recorded:          # OTel gen_ai.system_instructions
            text, a = _text_of(recorded["instructions"])
            system_parts.append(text)
            approx |= a
        if isinstance(recorded.get("system"), (str, list)):
            text, a = _text_of(recorded["system"])
            system_parts.append(text)
            approx |= a
        messages = recorded.get("messages")
    else:
        messages = recorded
    if not isinstance(messages, list) or not messages:
        raise ValueError("no messages were recorded for this call")

    out: list[dict] = []
    for m in messages:
        if not isinstance(m, dict):
            text, a = _text_of(m)
            out.append({"role": "user", "content": text})
            approx |= a
            continue
        role = m.get("role", "user")
        content = m.get("content", m.get("parts"))
        text, a = _text_of(content)
        approx |= a
        if role in ("system", "developer"):
            system_parts.append(text)
            continue
        if role in ("tool", "function"):
            out.append({"role": "user", "content": f"[result of tool {m.get('name', '?')}]: {text}"})
            approx = True
            continue
        if m.get("tool_calls"):
            calls = "; ".join(f"{c.get('function', c).get('name', '?')}"
                              f"({c.get('function', c).get('arguments', '')})" for c in m["tool_calls"])
            text = (text + "\n" if text else "") + f"[tool calls: {calls}]"
            approx = True
        out.append({"role": "assistant" if role == "assistant" else "user", "content": text})

    merged: list[dict] = []
    for m in out:  # providers want alternating roles
        if merged and merged[-1]["role"] == m["role"]:
            merged[-1]["content"] += "\n\n" + m["content"]
        else:
            merged.append(dict(m))
    if merged and merged[0]["role"] != "user":
        merged.insert(0, {"role": "user", "content": "(continued conversation)"})
        approx = True
    if not merged:
        raise ValueError("the recorded call has only a system prompt")
    return ("\n\n".join(p for p in system_parts if p) or None), merged, approx


# --- calling models -----------------------------------------------------------------


class ReplayError(Exception):
    pass


@dataclass
class Answer:
    text: str
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: float
    model: str | None


def call_model(cfg: dict, system: str | None, messages: list[dict]) -> Answer:
    start = time.perf_counter()
    if cfg["provider"] == "anthropic":
        text, tin, tout, model = _anthropic(cfg, system, messages)
    else:
        text, tin, tout, model = _openai_compatible(cfg, system, messages)
    return Answer(text, tin, tout, (time.perf_counter() - start) * 1000, model)


def _anthropic(cfg: dict, system: str | None, messages: list[dict]):
    try:
        import anthropic
    except ImportError as exc:
        raise Error("Replaying on Claude needs the SDK: pip install 'agent-eval-loop[anthropic]'") from exc
    kwargs: dict = {"model": cfg["model"], "max_tokens": int(cfg.get("max_tokens") or 16000),
                    "messages": messages}
    if system:
        kwargs["system"] = system
    try:
        response = anthropic.Anthropic().messages.create(**kwargs)
    except anthropic.AuthenticationError as exc:
        raise Error("No Anthropic credentials: run `ant auth login` (or set ANTHROPIC_API_KEY)") from exc
    except anthropic.NotFoundError as exc:
        raise Error(f"Unknown model {cfg['model']!r}: {exc.message}") from exc
    except anthropic.RateLimitError as exc:
        raise ReplayError("rate limited after the SDK's retries") from exc
    except anthropic.APIStatusError as exc:
        raise ReplayError(f"API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise ReplayError(f"could not reach the API: {exc}") from exc
    if response.stop_reason == "refusal":
        raise ReplayError("the model refused")
    text = "".join(b.text for b in response.content if b.type == "text")
    return text, response.usage.input_tokens, response.usage.output_tokens, response.model


def _openai_compatible(cfg: dict, system: str | None, messages: list[dict]):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    body: dict = {"model": cfg["model"],
                  "messages": ([{"role": "system", "content": system}] if system else []) + messages}
    if cfg.get("max_tokens"):
        body["max_tokens"] = int(cfg["max_tokens"])
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key_env"):
        key = os.environ.get(cfg["api_key_env"])
        if not key:
            raise Error(f"Environment variable {cfg['api_key_env']} is not set")
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=600) as resp:
            reply = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise ReplayError(f"HTTP {exc.code} from {url}: {exc.read()[:300]!r}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReplayError(f"could not reach {url}: {exc}") from exc
    except ValueError as exc:
        raise ReplayError(f"{url} did not return JSON") from exc
    try:
        text = reply["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ReplayError(f"unexpected reply shape from {url}") from exc
    usage = reply.get("usage") or {}
    return text, usage.get("prompt_tokens"), usage.get("completion_tokens"), reply.get("model")


# --- selecting and replaying -----------------------------------------------------------


def select_calls(conn: sqlite3.Connection, *, capability: str | None = None, run_id: str | None = None,
                 since: str | None = None, all_calls: bool = False, limit: int = 20) -> list[sqlite3.Row]:
    sql = ("SELECT s.*, r.capability, r.started_at AS run_started FROM spans s JOIN runs r ON r.id = s.run_id"
           " WHERE s.kind = 'llm' AND s.input IS NOT NULL AND r.experiment_id IS NULL"
           " AND r.status != 'running'")
    args: list = []
    if capability:
        sql += " AND r.capability = ?"
        args.append(capability)
    if run_id:
        sql += " AND r.id = ?"
        args.append(run_id)
    if since:
        sql += " AND r.started_at >= ?"
        args.append(since)
    if not all_calls:  # each run's final LLM call: the one that produced the answer
        sql += (" AND s.rowid = (SELECT s2.rowid FROM spans s2 WHERE s2.run_id = s.run_id"
                " AND s2.kind = 'llm' ORDER BY s2.started_at DESC, s2.rowid DESC LIMIT 1)")
    sql += " ORDER BY r.started_at DESC, s.started_at LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


@dataclass
class ModelResult:
    key: str
    model: str
    calls: int = 0
    errors: list[str] = field(default_factory=list)
    approximate: int = 0
    latency: list[float] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float | None = 0.0
    judged: int = 0
    judge_passed: int = 0
    judge_totals: list[float] = field(default_factory=list)
    judge_errors: int = 0
    experiment: str | None = None


def _judge_answer(rubric, conn, run_id: str, answer: str) -> tuple[dict | None, str | None]:
    from .judge import JudgeError, ask, build_prompt

    run = load_run(conn, run_id)
    if not rubric.applies_to(run.capability):
        return None, None
    try:
        scores, _ = ask(rubric, build_prompt(rubric, run, answer=answer))
    except JudgeError as exc:
        return None, str(exc)
    total, passed = rubric.verdict({k: v["score"] for k, v in scores.items()})
    return {"total": total, "passed": passed}, None


def original(conn: sqlite3.Connection, calls: list[sqlite3.Row], prices: dict, rubric=None,
             all_calls: bool = False) -> ModelResult:
    """The recorded calls as they were, judged on the delivered answer."""
    from .judge import JUDGE_PREFIX, judge_runs

    models = sorted({c["model"] or "?" for c in calls})
    result = ModelResult("original", ", ".join(models))
    for c in calls:
        result.calls += 1
        if c["ended_at"] and c["started_at"]:
            from datetime import datetime
            delta = datetime.fromisoformat(c["ended_at"]) - datetime.fromisoformat(c["started_at"])
            result.latency.append(delta.total_seconds() * 1000)
        result.tokens_in += c["tokens_in"] or 0
        result.tokens_out += c["tokens_out"] or 0
        part = cost(prices.get(c["model"] or ""), c["tokens_in"], c["tokens_out"])
        result.cost = None if part is None or result.cost is None else result.cost + part
    if rubric and not all_calls:
        run_ids = sorted({c["run_id"] for c in calls})
        missing = [r for r in run_ids if conn.execute(
            "SELECT 1 FROM scores WHERE run_id = ? AND scorer = ?", (r, JUDGE_PREFIX + rubric.id)).fetchone() is None]
        applicable = [r for r in missing if rubric.applies_to(load_run(conn, r).capability)]
        if applicable:
            result.judge_errors += len(judge_runs(conn, rubric, applicable).errors)
        for r in run_ids:
            row = conn.execute("SELECT value, passed FROM scores WHERE run_id = ? AND scorer = ?",
                               (r, JUDGE_PREFIX + rubric.id)).fetchone()
            if row:
                result.judged += 1
                result.judge_passed += row["passed"]
                result.judge_totals.append(row["value"])
    return result


def replay(conn: sqlite3.Connection, key: str, cfg: dict, calls: list[sqlite3.Row], *, rubric=None,
           all_calls: bool = False, progress=None) -> ModelResult:
    from .experiments import unique_name

    result = ModelResult(key, cfg["model"])
    name = unique_name(conn, f"replay-{key}")
    experiment_id = str(uuid.uuid4())
    variant = {"kind": "replay", "label": key, "provider": cfg["provider"], "model": cfg["model"],
               "base_url": cfg.get("base_url"), "rubric": rubric.id if rubric else None,
               "all_calls": all_calls}
    with conn:
        conn.execute("INSERT INTO experiments (id, project_id, name, dataset_id, variant, repetitions,"
                     " status, created_at) VALUES (?, (SELECT id FROM projects), ?, NULL, ?, 1, 'running', ?)",
                     (experiment_id, name, json.dumps(variant), now()))
    result.experiment = name
    for i, c in enumerate(calls, 1):
        result.calls += 1
        detail: dict = {"source_run": c["run_id"], "source_span": c["id"], "source_model": c["model"]}
        answer: Answer | None = None
        passed = False
        try:
            system, messages, approx = to_chat(json.loads(c["input"]))
            detail["approximate"] = approx
            result.approximate += approx
            answer = call_model(cfg, system, messages)
        except (ValueError, ReplayError) as exc:
            detail["error"] = str(exc)
            result.errors.append(f"{c['id'][:8]}: {exc}")
        if answer is not None:
            result.latency.append(answer.latency_ms)
            result.tokens_in += answer.tokens_in or 0
            result.tokens_out += answer.tokens_out or 0
            part = cost(cfg.get("price"), answer.tokens_in, answer.tokens_out)
            result.cost = None if part is None or result.cost is None else result.cost + part
            passed = True
            if rubric and not all_calls:
                verdict, err = _judge_answer(rubric, conn, c["run_id"], answer.text)
                if err:
                    detail["judge"] = {"error": err}
                    result.judge_errors += 1
                    passed = False
                elif verdict:
                    detail["judge"] = verdict
                    result.judged += 1
                    result.judge_passed += verdict["passed"]
                    result.judge_totals.append(verdict["total"])
                    passed = verdict["passed"]
        with conn:
            conn.execute(
                "INSERT INTO experiment_results (experiment_id, case_id, repetition, category, passed,"
                " run_id, answer, detail, latency_ms, tokens_in, tokens_out)"
                " VALUES (?, ?, 1, 'REPLAY', ?, ?, ?, ?, ?, ?, ?)",
                (experiment_id, c["id"], int(passed), c["run_id"], answer.text if answer else None,
                 json.dumps(detail), answer.latency_ms if answer else None,
                 answer.tokens_in if answer else None, answer.tokens_out if answer else None))
        if progress:
            progress(i, len(calls))
    with conn:
        conn.execute("UPDATE experiments SET status = 'done', summary = ? WHERE id = ?",
                     (json.dumps({"results": result.calls, "passed": result.judge_passed if rubric
                                  else result.calls - len(result.errors),
                                  "errors": len(result.errors)}), experiment_id))
    return result


def format_results(results: list[ModelResult], *, judged: bool) -> str:
    head = f"{'model':<24}{'calls':>6}{'errors':>8}{'latency':>10}{'tokens in/out':>16}{'cost':>10}"
    if judged:
        head += f"{'judge pass':>12}{'mean':>7}"
    lines = [head]
    for r in results:
        lat = f"{sum(r.latency) / len(r.latency):.0f} ms" if r.latency else "—"
        n = max(1, r.calls - len(r.errors))
        toks = f"{r.tokens_in / n:.0f}/{r.tokens_out / n:.0f}"
        money = "—" if r.cost is None else f"${r.cost:.4f}"
        label = r.key if r.key == "original" else f"{r.key} ({r.model})"
        line = f"{label[:23]:<24}{r.calls:>6}{len(r.errors):>8}{lat:>10}{toks:>16}{money:>10}"
        if judged:
            rate = f"{r.judge_passed}/{r.judged}" if r.judged else "—"
            mean = f"{sum(r.judge_totals) / len(r.judge_totals):.1f}" if r.judge_totals else "—"
            line += f"{rate:>12}{mean:>7}"
        lines.append(line)
    lines.append("tokens are per call; cost is the total, from the prices in evals/models.json "
                 "(— when a price is missing)")
    approx = sum(r.approximate for r in results)
    if approx:
        lines.append(f"approximate: {approx} replayed call(s) had tool calls or results flattened to "
                     "text; tools were not run again")
    for r in results:
        if r.judge_errors:
            lines.append(f"{r.key}: {r.judge_errors} judge error(s), not counted as passes")
        for e in r.errors[:5]:
            lines.append(f"{r.key}: error {e}")
    return "\n".join(lines)
