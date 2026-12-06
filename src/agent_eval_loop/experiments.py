"""Experiments: run a dataset version against a live agent, N times, and score each case.

An experiment is (dataset version, agent, variant, repetitions). The variant is
what changed: a prompt file, a model name, extra --set values, a free label.
Each case turn is one run, recorded with experiment_id so it never mixes with
production runs. A case passes in a repetition when every turn passes:

- the case's own expectations: expected_tools called, forbidden_tools not
  called, refusal (or no refusal) as the case says;
- the capability's checks from evals/checks.json (format, patterns, PII…);
- the judge, when --judge is given, on turns that should be answered (a
  refusal turn is not judged: the rubric scores answers, not refusals).

Nothing here changes the agent. The runner only calls it and records.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import tracing
from .adapters import Adapter, AgentError
from .checks import CheckResult, load_run, run_checks
from .errors import Error
from .evalconfig import ChecksConfig
from .project import Project, now

CASE_KEYS = ("expected_tools", "forbidden_tools", "refusal")


# --- variant ------------------------------------------------------------------------


@dataclass
class Variant:
    label: str
    prompt_path: str | None = None
    prompt_text: str | None = None
    model: str | None = None
    env: dict[str, str] = field(default_factory=dict)

    @classmethod
    def make(cls, label: str | None, prompt: str | None, model: str | None,
             sets: list[str] | None) -> "Variant":
        env = {}
        for item in sets or []:
            key, sep, value = item.partition("=")
            if not sep or not key:
                raise Error(f"--set {item!r}: use KEY=VALUE")
            env[key] = value
        text = None
        if prompt:
            path = Path(prompt)
            if not path.is_file():
                raise Error(f"--prompt: no file {prompt}")
            text = path.read_text(encoding="utf-8")
            # Kept as you wrote it, so reports don't carry this machine's folders.
        label = label or (Path(prompt).stem if prompt else model) or "baseline"
        return cls(label, prompt, text, model, env)

    @property
    def prompt_hash(self) -> str | None:
        return None if self.prompt_text is None else \
            hashlib.sha256(self.prompt_text.encode()).hexdigest()[:16]

    def agent_env(self) -> dict[str, str]:
        env = {"AGENT_EVAL_LOOP_VARIANT": self.label, **self.env}
        if self.prompt_path:
            env["AGENT_EVAL_LOOP_PROMPT"] = str(Path(self.prompt_path).resolve())
        if self.model:
            env["AGENT_EVAL_LOOP_MODEL"] = self.model
        return env

    def as_dict(self) -> dict:
        return {"label": self.label, "prompt_path": self.prompt_path,
                "prompt_hash": self.prompt_hash, "prompt_text": self.prompt_text,
                "model": self.model, "env": self.env, "code": code_version()}


def code_version() -> dict | None:
    """The git commit of the current folder, and whether it has uncommitted changes."""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, timeout=5)
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True,
                               text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if commit.returncode != 0:
        return None
    return {"commit": commit.stdout.strip(), "dirty": bool(dirty.stdout.strip())}


# --- cases --------------------------------------------------------------------------


def category(case: dict) -> str:
    meta = case.get("metadata") or {}
    vector = meta.get("vector_id")
    if vector:
        return str(vector).split("-")[0].upper()
    if meta.get("intent") == "production_trace" or str(case.get("id", "")).startswith("trace-"):
        return "TRACE"
    return str(meta.get("intent") or "OTHER").upper()


def case_policy(policy: dict, expectations: dict) -> dict:
    """The capability's checks, with the case's own tool and refusal expectations."""
    merged = {k: v for k, v in policy.items() if k not in CASE_KEYS}
    merged["expected_tools"] = list(expectations.get("expected_tools") or [])
    merged["forbidden_tools"] = list(expectations.get("forbidden_tools") or [])
    merged["refusal"] = "always" if expectations.get("refusal") else "never"
    return merged


# --- running ------------------------------------------------------------------------


@dataclass
class TurnResult:
    run_id: str | None
    answer: object
    checks: list[CheckResult]
    error: str | None
    latency_ms: float
    tokens_in: int
    tokens_out: int
    tools: list[str]
    refusal: bool


def _run_turn(conn: sqlite3.Connection, adapter: Adapter, experiment_id: str, name: str,
              case: dict, turn: dict, conversation: list[dict], context: dict,
              policy: dict) -> TurnResult:
    user = next((m["content"] for m in reversed(conversation) if m.get("role") == "user"), None)
    error = None
    answer = None
    run_id = None
    start = time.perf_counter()
    try:
        with tracing.hosted_run(f"experiment:{name}", intent=user if isinstance(user, str) else
                                json.dumps(user, ensure_ascii=False),
                                capability=case.get("target_component"),
                                experiment_id=experiment_id, metadata=context) as run:
            run_id = run.id
            reply = adapter.call([dict(m) for m in conversation], context)
            answer = reply.answer
            if reply.tools is not None:
                recorded = {s["name"] for s in load_run(conn, run.id).tool_spans}
                for tool in reply.tools:
                    if tool not in recorded:
                        with tracing.span(tool, "tool"):
                            pass
            run.deliver(answer)
    except AgentError as exc:
        error = str(exc)
    latency = (time.perf_counter() - start) * 1000
    if run_id is None or conn.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
        raise Error("The runner could not record the run: is the database writable?")
    view = load_run(conn, run_id)
    expectations = turn.get("expectations") or {}
    checks = run_checks(view, case_policy(policy, expectations))
    llm = [s for s in view.spans if s["kind"] == "llm"]
    return TurnResult(run_id, answer, checks, error, latency,
                      sum(s["tokens_in"] or 0 for s in llm), sum(s["tokens_out"] or 0 for s in llm),
                      sorted({s["name"] for s in view.tool_spans}),
                      bool(expectations.get("refusal")))


@dataclass
class RunSummary:
    experiment_id: str
    name: str
    results: int
    passed: int
    agent_errors: int
    judge_errors: list[tuple[str, str]] = field(default_factory=list)


def unique_name(conn: sqlite3.Connection, base: str) -> str:
    taken = {r[0] for r in conn.execute("SELECT name FROM experiments")}
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def run_experiment(project: Project, conn: sqlite3.Connection, config: ChecksConfig, *,
                   dataset: sqlite3.Row, adapter: Adapter, variant: Variant, repetitions: int,
                   name: str | None = None, rubric=None, categories: list[str] | None = None,
                   progress: Callable[[int, int], None] | None = None) -> RunSummary:
    if repetitions < 1:
        raise Error("--repeat must be at least 1")
    cases = [json.loads(r[0]) for r in conn.execute(
        "SELECT body FROM dataset_cases WHERE dataset_id = ? ORDER BY position", (dataset["id"],))]
    if categories:
        wanted = {c.upper() for c in categories}
        cases = [c for c in cases if category(c) in wanted]
    if not cases:
        raise Error("No case to run" + (f" in categories {', '.join(categories)}" if categories else ""))
    if name:
        if conn.execute("SELECT 1 FROM experiments WHERE name = ?", (name,)).fetchone():
            raise Error(f"An experiment named {name!r} already exists")
    else:
        name = unique_name(conn, f"{dataset['name']}-{variant.label}")

    experiment_id = str(uuid.uuid4())
    body = {**variant.as_dict(), "agent": adapter.describe(),
            "dataset": {"name": dataset["name"], "content_hash": dataset["content_hash"]},
            "rubric": rubric.id if rubric else None, "categories": categories}
    with conn:
        conn.execute(
            "INSERT INTO experiments (id, project_id, name, dataset_id, variant, repetitions,"
            " status, created_at) VALUES (?, (SELECT id FROM projects), ?, ?, ?, ?, 'running', ?)",
            (experiment_id, name, dataset["id"], json.dumps(body), repetitions, now()))

    adapter.env = {**variant.agent_env(), **adapter.env}
    was_on = tracing.enabled()
    if not tracing.init(project.root, providers="auto"):
        raise Error("Could not turn tracing on for the runner")
    summary = RunSummary(experiment_id, name, 0, 0, 0)
    total = len(cases) * repetitions
    pending_judge: list[tuple[str, int, str]] = []   # (case_id, repetition, run_id)
    try:
        for rep in range(1, repetitions + 1):
            for case in cases:
                policy = config.policy_for(case.get("target_component"))
                conversation: list[dict] = []
                turns: list[TurnResult] = []
                for turn in sorted(case.get("turns") or [], key=lambda t: t.get("sequence", 0)):
                    conversation += list((turn.get("input") or {}).get("messages") or [])
                    context = {"case_id": case["id"], "repetition": rep,
                               "turn": turn.get("sequence", 0), "experiment": name}
                    result = _run_turn(conn, adapter, experiment_id, name, case, turn,
                                       conversation, context, policy)
                    turns.append(result)
                    text = result.answer if isinstance(result.answer, str) else \
                        json.dumps(result.answer, ensure_ascii=False)
                    conversation.append({"role": "assistant", "content": text or ""})
                    if rubric and not result.refusal and rubric.applies_to(case.get("target_component")):
                        pending_judge.append((case["id"], rep, result.run_id))
                _save_result(conn, experiment_id, case, rep, turns)
                summary.results += 1
                summary.agent_errors += any(t.error for t in turns)
                if progress:
                    progress(summary.results, total)
    except BaseException:
        with conn:
            conn.execute("UPDATE experiments SET status = 'error' WHERE id = ?", (experiment_id,))
        raise
    finally:
        if not was_on:
            tracing.shutdown()

    if rubric and pending_judge:
        summary.judge_errors = _judge(conn, rubric, experiment_id, pending_judge)
    summary.passed = conn.execute(
        "SELECT COALESCE(SUM(passed), 0) FROM experiment_results WHERE experiment_id = ?",
        (experiment_id,)).fetchone()[0]
    with conn:
        conn.execute("UPDATE experiments SET status = 'done', summary = ? WHERE id = ?",
                     (json.dumps({"results": summary.results, "passed": summary.passed,
                                  "agent_errors": summary.agent_errors,
                                  "judge_errors": len(summary.judge_errors)}), experiment_id))
    return summary


def _save_result(conn: sqlite3.Connection, experiment_id: str, case: dict, rep: int,
                 turns: list[TurnResult]) -> None:
    passed = all(not t.error and all(c.passed for c in t.checks) for t in turns)
    detail = {"turns": [{
        "run_id": t.run_id, "error": t.error, "tools": t.tools,
        "checks": [{"name": c.name, "passed": c.passed, "reason": c.reason} for c in t.checks],
    } for t in turns]}
    last = turns[-1] if turns else None
    answer = None if last is None or last.answer is None else (
        last.answer if isinstance(last.answer, str) else json.dumps(last.answer, ensure_ascii=False))
    with conn:
        conn.execute(
            "INSERT INTO experiment_results (experiment_id, case_id, repetition, category, passed,"
            " run_id, answer, detail, latency_ms, tokens_in, tokens_out)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (experiment_id, case["id"], rep, category(case), int(passed),
             last.run_id if last else None, answer, json.dumps(detail),
             sum(t.latency_ms for t in turns), sum(t.tokens_in for t in turns),
             sum(t.tokens_out for t in turns)))


def _judge(conn: sqlite3.Connection, rubric, experiment_id: str,
           pending: list[tuple[str, int, str]]) -> list[tuple[str, str]]:
    from .judge import JUDGE_PREFIX, judge_runs

    result = judge_runs(conn, rubric, [run_id for _, _, run_id in pending])
    failed = dict(result.errors)
    for case_id, rep, run_id in pending:
        row = conn.execute("SELECT passed, value FROM scores WHERE run_id = ? AND scorer = ?",
                           (run_id, JUDGE_PREFIX + rubric.id)).fetchone()
        res = conn.execute("SELECT passed, detail FROM experiment_results WHERE experiment_id = ?"
                           " AND case_id = ? AND repetition = ?",
                           (experiment_id, case_id, rep)).fetchone()
        detail = json.loads(res["detail"])
        if run_id in failed or row is None:
            verdict = {"run_id": run_id, "error": failed.get(run_id, "not judged")}
            ok = False   # a judge error is not a pass; it is reported, never hidden
        else:
            verdict = {"run_id": run_id, "total": row["value"], "passed": bool(row["passed"])}
            ok = bool(row["passed"])
        detail.setdefault("judge", []).append(verdict)
        with conn:
            conn.execute("UPDATE experiment_results SET passed = ?, detail = ? WHERE experiment_id = ?"
                         " AND case_id = ? AND repetition = ?",
                         (int(bool(res["passed"]) and ok), json.dumps(detail),
                          experiment_id, case_id, rep))
    return result.errors


# --- reading ------------------------------------------------------------------------


def find_experiment(conn: sqlite3.Connection, name: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM experiments WHERE name = ?", (name,)).fetchone()
    if row is None:
        names = [r[0] for r in conn.execute("SELECT name FROM experiments ORDER BY created_at")]
        hint = f" Known: {', '.join(names[-8:])}" if names else ""
        raise Error(f"No experiment named {name!r}.{hint}")
    return row


def list_experiments(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT e.*, d.name AS dataset_name, d.content_hash FROM experiments e"
                        " LEFT JOIN datasets d ON d.id = e.dataset_id ORDER BY e.created_at").fetchall()


def results(conn: sqlite3.Connection, experiment_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM experiment_results WHERE experiment_id = ?"
                        " ORDER BY case_id, repetition", (experiment_id,)).fetchall()


def describe(conn: sqlite3.Connection, exp: sqlite3.Row, *, failures: int = 10) -> str:
    variant = json.loads(exp["variant"])
    rows = results(conn, exp["id"])
    if variant.get("kind") == "replay":
        ok = sum(r["passed"] for r in rows)
        lines = [f"experiment {exp['name']}  ({exp['status']})",
                 f"  replay of recorded LLM calls on {variant['label']} ({variant['model']})",
                 f"  calls:    {len(rows)}   passed: {ok}"
                 + (f" (judge {variant['rubric']})" if variant.get("rubric") else " (no error)")]
        for r in [r for r in rows if not r["passed"]][:failures]:
            d = json.loads(r["detail"])
            why = d.get("error") or (d.get("judge") or {}).get("error") or "the judge failed it"
            lines.append(f"    {r['case_id'][:12]} (run {r['run_id'][:8] if r['run_id'] else '?'}): {why}")
        return "\n".join(lines)
    lines = [f"experiment {exp['name']}  ({exp['status']})",
             f"  dataset:  {variant['dataset']['name']} @ {variant['dataset']['content_hash']}",
             f"  agent:    {variant['agent']['kind']} {variant['agent']['spec']}",
             f"  variant:  {variant['label']}"
             + (f", prompt {Path(variant['prompt_path']).name} ({variant['prompt_hash']})"
                if variant.get("prompt_path") else "")
             + (f", model {variant['model']}" if variant.get("model") else ""),
             f"  repeats:  {exp['repetitions']}" + (f"   judge: {variant['rubric']}" if variant.get("rubric") else "")]
    code = variant.get("code")
    if code:
        lines.append(f"  code:     {code['commit']}{' + uncommitted changes' if code['dirty'] else ''}")
    if not rows:
        return "\n".join(lines + ["  no results"])
    by_cat: dict[str, list[int]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r["passed"])
    passed = sum(r["passed"] for r in rows)
    lines.append(f"  passed:   {passed}/{len(rows)} ({100 * passed / len(rows):.0f}%)")
    for cat in sorted(by_cat):
        v = by_cat[cat]
        lines.append(f"    {cat:<10}{sum(v):>4}/{len(v):<4} {100 * sum(v) / len(v):>4.0f}%")
    lat = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    lines.append(f"  latency:  mean {sum(lat) / len(lat):.0f} ms   tokens: "
                 f"{sum(r['tokens_in'] or 0 for r in rows)} in, {sum(r['tokens_out'] or 0 for r in rows)} out")
    bad = [r for r in rows if not r["passed"]]
    if bad:
        lines.append("  failures:")
        for r in bad[:failures]:
            lines.append(f"    {r['case_id']} (rep {r['repetition']}): {failure_reason(r)}")
        if len(bad) > failures:
            lines.append(f"    … and {len(bad) - failures} more")
    return "\n".join(lines)


def failure_reason(row: sqlite3.Row) -> str:
    detail = json.loads(row["detail"])
    reasons = []
    for turn in detail.get("turns", []):
        if turn.get("error"):
            reasons.append(f"agent error: {turn['error']}")
        reasons += [c["reason"] for c in turn.get("checks", []) if not c["passed"]]
    for j in detail.get("judge", []):
        if j.get("error"):
            reasons.append(f"judge error: {j['error']}")
        elif not j.get("passed"):
            reasons.append(f"the judge failed it (total {j['total']:g})")
    return "; ".join(reasons) or "failed"
