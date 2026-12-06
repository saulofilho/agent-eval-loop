"""Where the agent fails most: production checks, the judge, and the latest experiments.

Read-only. Ranks what failed, by how often, with example runs and cases, so the
next step (a correction, a prompt change, a new check) is obvious.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict

from .experiments import failure_reason
from .judge import JUDGE_PREFIX
from .scoring import CHECK_PREFIX

EXAMPLES = 3


def _pct(part: int, whole: int) -> str:
    return "—" if not whole else f"{100 * part / whole:.0f}%"


def production(conn: sqlite3.Connection, capability: str | None = None) -> list[str]:
    sql = ("SELECT s.run_id, s.scorer, s.passed, s.detail, r.capability, r.intent FROM scores s"
           " JOIN runs r ON r.id = s.run_id WHERE r.experiment_id IS NULL")
    args: list = []
    if capability:
        sql += " AND r.capability = ?"
        args.append(capability)
    rows = conn.execute(sql, args).fetchall()
    if not rows:
        return ["No scored production runs yet: record runs, then `score`."]
    out: list[str] = []
    by_cap: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        by_cap[r["capability"] or "(no capability)"].append(r)
    for cap, items in sorted(by_cap.items()):
        checked = {r["run_id"] for r in items if r["scorer"].startswith(CHECK_PREFIX)}
        failed_runs = {r["run_id"] for r in items if r["scorer"].startswith(CHECK_PREFIX) and not r["passed"]}
        out.append(f"## {cap}: {len(failed_runs)} of {len(checked)} checked runs fail a check "
                   f"({_pct(len(failed_runs), len(checked))})")
        fails: Counter = Counter()
        totals: Counter = Counter()
        examples: dict[str, list[str]] = defaultdict(list)
        for r in items:
            if not r["scorer"].startswith(CHECK_PREFIX):
                continue
            name = r["scorer"][len(CHECK_PREFIX):]
            totals[name] += 1
            if not r["passed"]:
                fails[name] += 1
                if len(examples[name]) < EXAMPLES:
                    reason = json.loads(r["detail"] or "{}").get("reason", "")
                    examples[name].append(f"{r['run_id'][:8]} “{(r['intent'] or '')[:60]}”: {reason}")
        if fails:
            out.append("Checks, most failures first:")
            for name, n in fails.most_common():
                out.append(f"- {name}: {n}/{totals[name]} runs ({_pct(n, totals[name])})")
                out += [f"    e.g. {x}" for x in examples[name]]
        zeros: Counter = Counter()
        judged = 0
        judge_fail = 0
        for r in items:
            if r["scorer"].startswith(JUDGE_PREFIX):
                judged += 1
                judge_fail += not r["passed"]
                for cid, item in (json.loads(r["detail"] or "{}").get("criteria") or {}).items():
                    if item.get("score") == 0:
                        zeros[cid] += 1
        if judged:
            out.append(f"Judge: {judge_fail}/{judged} judged runs fail ({_pct(judge_fail, judged)})"
                       + ("; criteria scored 0 most often: "
                          + ", ".join(f"{c} ({n})" for c, n in zeros.most_common(4)) if zeros else ""))
        out.append("")
    return out


def experiments(conn: sqlite3.Connection, limit: int = 3) -> list[str]:
    exps = conn.execute(
        "SELECT * FROM experiments WHERE status = 'done' ORDER BY created_at DESC").fetchall()
    exps = [e for e in exps if json.loads(e["variant"]).get("kind") != "replay"][:limit]
    if not exps:
        return ["No experiments yet: `experiment run` a dataset against the agent."]
    out = []
    for exp in exps:
        rows = conn.execute("SELECT * FROM experiment_results WHERE experiment_id = ?", (exp["id"],)).fetchall()
        passed = sum(r["passed"] for r in rows)
        out.append(f"## {exp['name']}: {passed}/{len(rows)} passed ({_pct(passed, len(rows))})")
        cats: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for r in rows:
            cats[r["category"]].append(r)
        ranked = sorted(cats.items(), key=lambda kv: (-sum(not r["passed"] for r in kv[1]) / len(kv[1]), kv[0]))
        for cat, items in ranked:
            bad = [r for r in items if not r["passed"]]
            if not bad:
                continue
            out.append(f"- {cat}: {len(bad)}/{len(items)} failed ({_pct(len(bad), len(items))})")
            seen = set()
            for r in bad:
                if r["case_id"] in seen or len(seen) >= EXAMPLES:
                    continue
                seen.add(r["case_id"])
                out.append(f"    e.g. {r['case_id']}: {failure_reason(r)}")
        if passed == len(rows):
            out.append("- every case passed")
        out.append("")
    return out


def summary(conn: sqlite3.Connection, capability: str | None = None) -> str:
    return "\n".join(["# Where it fails most", "", "Production runs", ""] + production(conn, capability)
                     + ["Latest experiments", ""] + experiments(conn)).rstrip()
