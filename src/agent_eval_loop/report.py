"""Text report: checks, judge scores and judge × human agreement, per capability."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict

from .judge import JUDGE_PREFIX
from .review import agreement
from .scoring import CHECK_PREFIX

FEW = 10  # below this many pairs, agreement numbers are noise


def _pct(part: int, whole: int) -> str:
    return "—" if not whole else f"{100 * part / whole:.0f}%"


def _bar(count: int, top: int, width: int = 24) -> str:
    return "█" * max(1, round(width * count / top)) if count else ""


def build(conn: sqlite3.Connection, *, capability: str | None = None) -> str:
    where, args = "WHERE r.status != 'running' AND r.experiment_id IS NULL", []
    if capability:
        where += " AND r.capability = ?"
        args.append(capability)
    runs = conn.execute(f"SELECT r.id, r.capability FROM runs r {where}", args).fetchall()
    if not runs:
        return "No finished runs to report on."
    cap_of = {r["id"]: r["capability"] or "(no capability)" for r in runs}
    placeholders = ",".join("?" * len(cap_of))
    scores = conn.execute(
        f"SELECT run_id, scorer, value, passed, detail FROM scores WHERE run_id IN ({placeholders})",
        list(cap_of)).fetchall()

    by_cap: dict[str, list[str]] = defaultdict(list)
    for run_id, cap in cap_of.items():
        by_cap[cap].append(run_id)
    checks: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    checked_runs: dict[str, set] = defaultdict(set)
    judged: dict[str, dict[str, list[sqlite3.Row]]] = defaultdict(lambda: defaultdict(list))
    for s in scores:
        cap = cap_of[s["run_id"]]
        if s["scorer"].startswith(CHECK_PREFIX):
            checks[cap][s["scorer"][len(CHECK_PREFIX):]].append(s["passed"])
            checked_runs[cap].add(s["run_id"])
        elif s["scorer"].startswith(JUDGE_PREFIX):
            judged[cap][s["scorer"][len(JUDGE_PREFIX):]].append(s)

    out: list[str] = []
    for cap in sorted(by_cap):
        n = len(by_cap[cap])
        out += [f"━━ {cap} " + "━" * max(3, 60 - len(cap)), f"runs: {n}", ""]

        if checks[cap]:
            run_pass = defaultdict(lambda: True)
            for s in scores:
                if cap_of[s["run_id"]] == cap and s["scorer"].startswith(CHECK_PREFIX):
                    run_pass[s["run_id"]] &= bool(s["passed"])
            all_ok = sum(run_pass.values())
            out.append(f"checks: {all_ok}/{len(run_pass)} runs pass every check "
                       f"({_pct(all_ok, len(run_pass))})")
            for name in sorted(checks[cap]):
                values = checks[cap][name]
                out.append(f"  {name:<18}{sum(values):>4}/{len(values):<4} {_pct(sum(values), len(values)):>5}")
            missing = n - len(checked_runs[cap])
            if missing:
                out.append(f"  {missing} run(s) without checks: run `agent-eval-loop score`")
        else:
            out.append("checks: none yet (run `agent-eval-loop score`)")
        out.append("")

        for rid in sorted(judged[cap]):
            rows = judged[cap][rid]
            totals = [int(r["value"]) for r in rows]
            passed = sum(r["passed"] for r in rows)
            post_hoc = sum(json.loads(r["detail"]).get("post_hoc", False) for r in rows)
            out.append(f"judge {rid}: {len(rows)}/{n} runs judged, pass {passed}/{len(rows)} "
                       f"({_pct(passed, len(rows))}), mean total {sum(totals) / len(totals):.1f}")
            if post_hoc:
                out.append(f"  {post_hoc} score(s) are post hoc: the run started before the "
                           "rubric was registered")
            per_criterion: dict[str, list[int]] = defaultdict(list)
            for r in rows:
                for cid, item in json.loads(r["detail"])["criteria"].items():
                    per_criterion[cid].append(item["score"])
            for cid, values in per_criterion.items():
                out.append(f"  {cid:<18}mean {sum(values) / len(values):.2f}")
            hist = Counter(totals)
            top = max(hist.values())
            out.append("  totals:")
            for total in sorted(hist):
                out.append(f"    {total:>3} {_bar(hist[total], top)} {hist[total]}")
            out.append("")

    rubric_ids = sorted({rid for cap in judged.values() for rid in cap})
    for rid in rubric_ids:
        a = agreement(conn, rid)
        out.append(f"━━ agreement {rid}: judge × human " + "━" * 20)
        if not a.n:
            out.append(f"no human reviews yet: run `agent-eval-loop review {rid}`")
        else:
            kappa = "—" if a.kappa is None else f"{a.kappa:.2f}"
            out.append(f"{a.n} runs reviewed by a person; pass/fail agreement "
                       f"{100 * a.pass_agreement:.0f}%, Cohen's kappa {kappa}")
            if a.n < FEW:
                out.append(f"  fewer than {FEW} reviews: treat these numbers as a rough sign only")
            for cid, m in a.criteria.items():
                out.append(f"  {cid:<18}exact {100 * m['exact']:.0f}%   mean |diff| {m['mean_abs_diff']:.2f}")
        out.append("")
    return "\n".join(out).rstrip()
