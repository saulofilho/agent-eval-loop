"""Blind human review and judge × human agreement.

A person scores a random sample of judged runs with the same rubric, without
seeing the judge's scores. The report then shows how often they agree. A judge
that disagrees with people is measuring something else.
"""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass
from typing import Callable

from .checks import RunView, load_run
from .judge import JUDGE_PREFIX, _clip
from .rubric import Rubric
from .scoring import save_score

HUMAN_PREFIX = "human:"


def candidates(conn: sqlite3.Connection, rubric: Rubric, *, sample: int, seed: int | None) -> list[str]:
    """Judged runs with no human score yet, sampled at random (reproducible with seed)."""
    ids = [r[0] for r in conn.execute(
        "SELECT r.id FROM runs r WHERE r.experiment_id IS NULL AND EXISTS (SELECT 1 FROM scores s WHERE s.run_id = r.id"
        " AND s.scorer = ?) AND NOT EXISTS (SELECT 1 FROM scores s WHERE s.run_id = r.id"
        " AND s.scorer = ?) ORDER BY r.started_at",
        (JUDGE_PREFIX + rubric.id, HUMAN_PREFIX + rubric.id))]
    return random.Random(seed).sample(ids, min(sample, len(ids)))


def render_run(run: RunView) -> str:
    lines = [f"REQUEST\n  {_clip(run.intent or '(none recorded)', 2000)}", "", "TOOL CALLS"]
    if not run.tool_spans:
        lines.append("  none")
    for i, s in enumerate(run.tool_spans, 1):
        lines.append(f"  {i}. {s['name']}({_clip(s['input'], 300)})")
        lines.append(f"     → {'ERROR ' + _clip(s['error'], 300) if s['error'] else _clip(s['output'], 300)}")
    shown = run.output if run.delivered else "(no answer was delivered)"
    lines += ["", "ANSWER", "  " + _clip(shown, 4000).replace("\n", "\n  ")]
    return "\n".join(lines)


@dataclass
class ReviewSummary:
    reviewed: int = 0
    skipped: int = 0
    quit: bool = False


def review(conn: sqlite3.Connection, rubric: Rubric, run_ids: list[str],
           ask: Callable[[str], str] | None = None,
           show: Callable[[str], None] | None = None) -> ReviewSummary:
    ask = ask or input
    show = show or print
    summary = ReviewSummary()
    for n, run_id in enumerate(run_ids, 1):
        run = load_run(conn, run_id)
        show(f"\n── run {n} of {len(run_ids)} ({run_id[:8]}) " + "─" * 30)
        show(render_run(run))
        scores: dict[str, int] = {}
        for c in rubric.criteria:
            levels = sorted(c["scale"], key=int)
            show(f"\n{c['id']}: {c['question']}")
            for k in levels:
                show(f"  {k} = {c['scale'][k]}")
            while True:
                answer = ask(f"score [{'/'.join(levels)}], s = skip run, q = quit: ").strip().lower()
                if answer in levels or answer in ("s", "q"):
                    break
                show("  please type one of the levels, s or q")
            if answer in ("s", "q"):
                break
            scores[c["id"]] = int(answer)
        if answer == "q":
            summary.quit = True
            break
        if answer == "s":
            summary.skipped += 1
            continue
        total, passed = rubric.verdict(scores)
        with conn:
            save_score(conn, run_id=run_id, scorer=HUMAN_PREFIX + rubric.id, value=float(total),
                       passed=passed, rubric_version=rubric.id,
                       detail={"criteria": {k: {"score": v} for k, v in scores.items()}})
        summary.reviewed += 1
    return summary


@dataclass
class Agreement:
    n: int
    pass_agreement: float | None
    kappa: float | None
    criteria: dict[str, dict]   # id -> {"exact": float, "mean_abs_diff": float}


def agreement(conn: sqlite3.Connection, rubric_id: str) -> Agreement:
    pairs = conn.execute(
        "SELECT j.passed AS jp, j.detail AS jd, h.passed AS hp, h.detail AS hd FROM scores j"
        " JOIN scores h ON h.run_id = j.run_id AND h.scorer = ? WHERE j.scorer = ?",
        (HUMAN_PREFIX + rubric_id, JUDGE_PREFIX + rubric_id)).fetchall()
    n = len(pairs)
    if not n:
        return Agreement(0, None, None, {})
    agree = sum(p["jp"] == p["hp"] for p in pairs) / n
    pj = sum(p["jp"] for p in pairs) / n
    ph = sum(p["hp"] for p in pairs) / n
    expected = pj * ph + (1 - pj) * (1 - ph)
    kappa = None if expected >= 1 else (agree - expected) / (1 - expected)
    per: dict[str, list[tuple[int, int]]] = {}
    for p in pairs:
        judge = json.loads(p["jd"])["criteria"]
        human = json.loads(p["hd"])["criteria"]
        for cid, item in human.items():
            if cid in judge:
                per.setdefault(cid, []).append((judge[cid]["score"], item["score"]))
    criteria = {
        cid: {"exact": sum(a == b for a, b in v) / len(v),
              "mean_abs_diff": sum(abs(a - b) for a, b in v) / len(v)}
        for cid, v in per.items()
    }
    return Agreement(n, agree, kappa, criteria)
