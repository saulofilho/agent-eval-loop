"""Static HTML report: one file, no network, no server.

Everything is rendered here, in Python, as plain HTML and inline SVG. A small
inline script adds hover details and a light/dark switch; with scripts off the
page still shows every number, because every chart has a table view.

The page holds what the database holds (requests, answers, scores), already
redacted. Treat the file like the database: by default it is written inside
.agent-eval-loop/, which stays out of git.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html import escape
from typing import Any, Iterable

from . import store, views
from .judge import JUDGE_PREFIX
from .project import Project, now
from .review import HUMAN_PREFIX, agreement
from .scoring import CHECK_PREFIX
from .version import __version__

FAILING_RUNS = 25
COMPARISONS = 6


def e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def pct(part: float, whole: float) -> str:
    return "—" if not whole else f"{100 * part / whole:.0f}%"


# --- data ----------------------------------------------------------------------------


@dataclass
class Capability:
    name: str
    runs: int
    checked: int = 0
    all_pass: int = 0
    checks: dict[str, list[int]] = field(default_factory=dict)
    judges: dict[str, dict] = field(default_factory=dict)


def _rubric_bodies(conn: sqlite3.Connection) -> dict[str, dict]:
    return {r["id"]: json.loads(r["body"]) for r in conn.execute("SELECT id, body FROM rubrics")}


def capabilities(conn: sqlite3.Connection, rubrics: dict[str, dict]) -> list[Capability]:
    runs = conn.execute("SELECT id, capability FROM runs WHERE status != 'running'"
                        " AND experiment_id IS NULL").fetchall()
    cap_of = {r["id"]: r["capability"] or "(no capability)" for r in runs}
    caps = {name: Capability(name, n) for name, n in Counter(cap_of.values()).items()}
    run_pass: dict[str, bool] = {}
    for s in conn.execute("SELECT s.run_id, s.scorer, s.value, s.passed, s.detail FROM scores s"
                          " JOIN runs r ON r.id = s.run_id WHERE r.experiment_id IS NULL"
                          " AND r.status != 'running'"):
        cap = caps[cap_of[s["run_id"]]]
        if s["scorer"].startswith(CHECK_PREFIX):
            cap.checks.setdefault(s["scorer"][len(CHECK_PREFIX):], []).append(s["passed"])
            run_pass[s["run_id"]] = run_pass.get(s["run_id"], True) and bool(s["passed"])
        elif s["scorer"].startswith(JUDGE_PREFIX):
            rid = s["scorer"][len(JUDGE_PREFIX):]
            j = cap.judges.setdefault(rid, {"totals": [], "passed": 0, "post_hoc": 0,
                                            "criteria": defaultdict(list)})
            detail = json.loads(s["detail"] or "{}")
            j["totals"].append(int(s["value"]))
            j["passed"] += s["passed"]
            j["post_hoc"] += bool(detail.get("post_hoc"))
            for cid, item in (detail.get("criteria") or {}).items():
                j["criteria"][cid].append(item["score"])
    for run_id, ok in run_pass.items():
        cap = caps[cap_of[run_id]]
        cap.checked += 1
        cap.all_pass += ok
    for cap in caps.values():
        for rid, j in cap.judges.items():
            body = rubrics.get(rid) or {}
            j["max"] = {c["id"]: max(int(k) for k in c["scale"]) for c in body.get("criteria", [])}
            j["max_total"] = sum(j["max"].values()) or max(j["totals"])
            j["min_total"] = (body.get("pass") or {}).get("min_total")
    return sorted(caps.values(), key=lambda c: c.name)


def failing_runs(conn: sqlite3.Connection, limit: int = FAILING_RUNS) -> list[dict]:
    rows = conn.execute(
        "SELECT r.id FROM runs r WHERE r.experiment_id IS NULL AND r.status != 'running' AND ("
        " r.status = 'error' OR EXISTS (SELECT 1 FROM scores s WHERE s.run_id = r.id AND s.passed = 0))"
        " ORDER BY r.started_at DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for (run_id,) in rows:
        run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        reasons = []
        for s in conn.execute("SELECT scorer, value, detail FROM scores WHERE run_id = ? AND passed = 0"
                              " ORDER BY scorer", (run_id,)):
            detail = json.loads(s["detail"] or "{}")
            if s["scorer"].startswith(CHECK_PREFIX):
                reasons.append((s["scorer"], detail.get("reason", "failed")))
            elif s["scorer"].startswith(JUDGE_PREFIX):
                low = [f"{cid} {item['score']}" for cid, item in (detail.get("criteria") or {}).items()
                       if item.get("score") == 0]
                reasons.append((s["scorer"], f"total {s['value']:g}" + (f"; 0 on {', '.join(low)}" if low else "")))
            elif s["scorer"].startswith(HUMAN_PREFIX):
                reasons.append((s["scorer"], f"a person failed it (total {s['value']:g})"))
        if run["status"] == "error" and not reasons:
            reasons.append(("status", "the run ended with an error"))
        out.append({"id": run_id, "started_at": run["started_at"], "capability": run["capability"],
                    "intent": run["intent"], "output": run["output"], "reasons": reasons,
                    "tree": views.format_run(conn, run, full=False)})
    return out


def experiment_rows(conn: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    tests, replays = [], []
    for exp in conn.execute("SELECT e.*, d.name AS dataset_name, d.content_hash FROM experiments e"
                            " LEFT JOIN datasets d ON d.id = e.dataset_id ORDER BY e.created_at"):
        variant = json.loads(exp["variant"])
        res = conn.execute("SELECT category, passed, latency_ms, tokens_in, tokens_out, detail"
                           " FROM experiment_results WHERE experiment_id = ?", (exp["id"],)).fetchall()
        lat = [r["latency_ms"] for r in res if r["latency_ms"] is not None]
        base = {"name": exp["name"], "created_at": exp["created_at"], "status": exp["status"],
                "results": len(res), "passed": sum(r["passed"] for r in res),
                "latency": sum(lat) / len(lat) if lat else None,
                "tokens": (sum((r["tokens_in"] or 0) + (r["tokens_out"] or 0) for r in res) / len(res))
                if res else None, "variant": variant}
        if variant.get("kind") == "replay":
            errors = sum(1 for r in res if json.loads(r["detail"]).get("error"))
            base.update(model=variant["model"], label=variant["label"], errors=errors,
                        rubric=variant.get("rubric"))
            replays.append(base)
        else:
            cats: dict[str, list[int]] = defaultdict(list)
            for r in res:
                cats[r["category"]].append(r["passed"])
            base.update(dataset=exp["dataset_name"], dataset_hash=exp["content_hash"],
                        repetitions=exp["repetitions"], label=variant.get("label"),
                        categories={k: (sum(v), len(v)) for k, v in sorted(cats.items())})
            tests.append(base)
    return tests, replays


def comparison_pairs(tests: list[dict], chosen: list[tuple[str, str]] | None) -> list[tuple[str, str]]:
    """Each experiment against the one before it on the same dataset, newest first."""
    if chosen:
        return chosen
    pairs = []
    last: dict[str, str] = {}
    for t in tests:
        if t["status"] != "done":
            continue
        if t["dataset"] in last:
            pairs.append((last[t["dataset"]], t["name"]))
        last[t["dataset"]] = t["name"]
    return pairs[::-1][:COMPARISONS]


# --- pieces ------------------------------------------------------------------------------


def tip_attrs(text: str) -> str:
    return f' tabindex="0" data-tip="{e(text)}"'


def stat(label: str, value: str, note: str = "") -> str:
    return (f'<div class="stat"><div class="stat-label">{e(label)}</div>'
            f'<div class="stat-value">{e(value)}</div>'
            + (f'<div class="stat-note">{e(note)}</div>' if note else "") + "</div>")


def status_badge(ok: bool, good: str = "pass", bad: str = "fail") -> str:
    icon = "✓" if ok else "✕"
    return f'<span class="badge {"good" if ok else "critical"}"><span aria-hidden="true">{icon}</span> {e(good if ok else bad)}</span>'


def meter_list(rows: Iterable[tuple[str, float, float, str]], *, caption: str) -> str:
    """name, value, maximum, figure text. One row per ratio; bars aligned."""
    items = []
    for name, value, maximum, figure in rows:
        share = 0 if not maximum else max(0.0, min(1.0, value / maximum))
        items.append(
            f'<div class="meter-row"{tip_attrs(f"{name}: {figure}")}>'
            f'<span class="meter-name">{e(name)}</span>'
            f'<span class="meter-track"><span class="meter-fill" style="width:{100 * share:.1f}%"></span></span>'
            f'<span class="meter-figure">{e(figure)}</span></div>')
    return f'<div class="meter-list" role="list" aria-label="{e(caption)}">{"".join(items)}</div>'


def table(headers: list[str], rows: list[list[str]], *, raw: bool = False, numeric: Iterable[int] = ()) -> str:
    num = set(numeric)
    head = "".join(f'<th{" class=num" if i in num else ""}>{e(h)}</th>' for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(
        f'<td{" class=num" if i in num else ""}>{cell if raw else e(cell)}</td>' for i, cell in enumerate(row))
        + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def table_view(headers: list[str], rows: list[list[str]], numeric: Iterable[int] = ()) -> str:
    return f'<details class="table-view"><summary>Table view</summary>{table(headers, rows, numeric=numeric)}</details>'


def histogram(totals: list[int], max_total: int, min_total: int | None, title: str) -> str:
    """Judge totals: one column per possible total, one series."""
    counts = Counter(totals)
    top = max(counts.values())
    width, height, left, bottom, top_pad = 640, 180, 36, 28, 12
    plot_h = height - bottom - top_pad
    n = max_total + 1
    band = (width - left - 8) / n
    bar = min(24.0, band * 0.6)
    ticks = sorted({0, top, (top + 1) // 2})
    parts = [f'<svg class="chart" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
             f'role="img" aria-label="{e(title)}">']
    for t in ticks:
        y = top_pad + plot_h * (1 - t / top)
        parts.append(f'<line class="grid" x1="{left}" x2="{width - 8}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{t}</text>')
    if min_total is not None:
        x = left + band * min_total
        parts.append(f'<line class="mark-line" x1="{x:.1f}" x2="{x:.1f}" y1="{top_pad - 4}" y2="{top_pad + plot_h}"/>'
                     f'<text class="tick" x="{x + 4:.1f}" y="{top_pad + 6}">pass mark {min_total}</text>')
    for total in range(n):
        cx = left + band * (total + 0.5)
        c = counts.get(total, 0)
        if c:
            h = plot_h * c / top
            y = top_pad + plot_h - h
            r = min(4.0, h / 2, bar / 2)
            path = (f"M{cx - bar / 2:.1f},{top_pad + plot_h:.1f} V{y + r:.1f} "
                    f"Q{cx - bar / 2:.1f},{y:.1f} {cx - bar / 2 + r:.1f},{y:.1f} H{cx + bar / 2 - r:.1f} "
                    f"Q{cx + bar / 2:.1f},{y:.1f} {cx + bar / 2:.1f},{y + r:.1f} V{top_pad + plot_h:.1f} Z")
            parts.append(f'<path class="series-1"{tip_attrs(f"total {total}: {c} run(s)")} d="{path}"/>'
                         f'<rect class="hit"{tip_attrs(f"total {total}: {c} run(s)")} x="{cx - band / 2:.1f}" '
                         f'y="{top_pad}" width="{band:.1f}" height="{plot_h}"/>')
        parts.append(f'<text class="tick" x="{cx:.1f}" y="{height - 10}" text-anchor="middle">{total}</text>')
    parts.append(f'<line class="axis" x1="{left}" x2="{width - 8}" y1="{top_pad + plot_h}" y2="{top_pad + plot_h}"/>')
    parts.append("</svg></div>")
    return '<div class="chart-scroll">' + "".join(parts)


def dumbbell(rows: list[tuple[str, float, float, str]], title: str) -> str:
    """Before → after per category, 0–100%. rows: (category, before, after, verdict)."""
    row_h, left, right, top_pad = 30, 96, 150, 10
    width = 640
    height = top_pad + row_h * len(rows) + 26
    plot_w = width - left - right
    x = lambda v: left + plot_w * v  # noqa: E731
    parts = [f'<svg class="chart" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
             f'role="img" aria-label="{e(title)}">']
    for t in (0, 0.5, 1):
        parts.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top_pad - 4}" '
                     f'y2="{height - 22}"/><text class="tick" x="{x(t):.1f}" y="{height - 6}" '
                     f'text-anchor="middle">{int(t * 100)}%</text>')
    for i, (name, before, after, verdict) in enumerate(rows):
        y = top_pad + row_h * i + row_h / 2
        tip = f"{name}: {before * 100:.0f}% → {after * 100:.0f}% ({verdict})"
        parts.append(f'<g class="row"{tip_attrs(tip)}>'
                     f'<rect class="hit" x="0" y="{y - row_h / 2:.1f}" width="{width}" height="{row_h}"/>'
                     f'<text class="label" x="{left - 12}" y="{y + 4:.1f}" text-anchor="end">{e(name)}</text>'
                     f'<line class="connector" x1="{x(before):.1f}" x2="{x(after):.1f}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<circle class="before" cx="{x(before):.1f}" cy="{y:.1f}" r="5"/>'
                     f'<circle class="after" cx="{x(after):.1f}" cy="{y:.1f}" r="5"/>'
                     f'<text class="value" x="{width - right + 14}" y="{y + 4:.1f}">'
                     f'{after * 100:.0f}% · {e(verdict)}</text></g>')
    parts.append("</svg></div>")
    legend = ('<div class="legend"><span><i class="key before"></i>before</span>'
              '<span><i class="key after"></i>after</span></div>')
    return legend + '<div class="chart-scroll">' + "".join(parts)


# --- sections -----------------------------------------------------------------------------


def section_overview(conn: sqlite3.Connection, caps: list[Capability], tests: list[dict]) -> str:
    totals = store.counts(conn)
    prod = conn.execute("SELECT COUNT(*) FROM runs WHERE experiment_id IS NULL").fetchone()[0]
    checked = sum(c.checked for c in caps)
    all_pass = sum(c.all_pass for c in caps)
    j_total = sum(len(j["totals"]) for c in caps for j in c.judges.values())
    j_pass = sum(j["passed"] for c in caps for j in c.judges.values())
    latest = tests[-1] if tests else None
    tiles = [
        stat("Runs recorded", f"{prod:,}", f"{len(caps)} capabilit{'y' if len(caps) == 1 else 'ies'}"),
        stat("Pass every check", pct(all_pass, checked), f"{all_pass} of {checked} checked runs"),
        stat("Judge pass rate", pct(j_pass, j_total), f"{j_pass} of {j_total} judged runs" if j_total else "no judge yet"),
        stat("Dataset versions", f"{totals['datasets']:,}",
             ", ".join(sorted({r[0] for r in conn.execute("SELECT name FROM datasets")})) or "none yet"),
        stat("Latest experiment", pct(latest["passed"], latest["results"]) if latest else "—",
             f"{latest['name']}" if latest else "none yet"),
    ]
    return f'<section id="overview"><h2>Overview</h2><div class="stats">{"".join(tiles)}</div></section>'


def section_capabilities(conn: sqlite3.Connection, caps: list[Capability]) -> str:
    if not caps:
        return ('<section id="capabilities"><h2>Scores per capability</h2>'
                '<p class="empty">No finished runs yet.</p></section>')
    out = ['<section id="capabilities"><h2>Scores per capability</h2>']
    for cap in caps:
        out.append(f'<article class="card"><h3>{e(cap.name)}</h3><p class="sub">{cap.runs} run(s); '
                   f'{cap.all_pass} of {cap.checked} pass every check</p>')
        if cap.checks:
            rows = [(name, sum(v), len(v), f"{sum(v)}/{len(v)} · {pct(sum(v), len(v))}")
                    for name, v in sorted(cap.checks.items())]
            out.append('<h4>Checks: runs passing each check</h4>'
                       + meter_list(rows, caption=f"checks for {cap.name}")
                       + table_view(["check", "passed", "runs", "rate"],
                                    [[n, str(p), str(t), pct(p, t)] for n, p, t, _ in rows], numeric=(1, 2, 3)))
        else:
            out.append('<p class="empty">No checks yet: run <code>agent-eval-loop score</code>.</p>')
        for rid, j in sorted(cap.judges.items()):
            n = len(j["totals"])
            out.append(f'<h4>Judge {e(rid)}: {j["passed"]}/{n} pass ({pct(j["passed"], n)})</h4>')
            if j["post_hoc"]:
                out.append(f'<p class="note">{j["post_hoc"]} score(s) are post hoc: the run started '
                           'before the rubric was registered.</p>')
            out.append(histogram(j["totals"], j["max_total"], j["min_total"], f"judge totals for {cap.name}"))
            hist = Counter(j["totals"])
            out.append(table_view(["total", "runs"], [[str(t), str(hist[t])] for t in sorted(hist)], numeric=(0, 1)))
            crit = [(cid, sum(v) / len(v), j["max"].get(cid, max(v) or 1),
                     f"mean {sum(v) / len(v):.2f} of {j['max'].get(cid, max(v) or 1)}")
                    for cid, v in j["criteria"].items()]
            if crit:
                out.append('<h4 class="minor">Mean score per criterion</h4>'
                           + meter_list(crit, caption=f"criteria for {rid}"))
        out.append("</article>")
    rubric_ids = sorted({rid for c in caps for rid in c.judges})
    for rid in rubric_ids:
        a = agreement(conn, rid)
        out.append(f'<article class="card"><h3>Judge × human: {e(rid)}</h3>')
        if not a.n:
            out.append(f'<p class="empty">No human reviews yet: run <code>agent-eval-loop review {e(rid)}</code>.</p>')
        else:
            kappa = "—" if a.kappa is None else f"{a.kappa:.2f}"
            out.append('<div class="stats">' + stat("Reviewed by a person", str(a.n))
                       + stat("Pass/fail agreement", f"{100 * a.pass_agreement:.0f}%")
                       + stat("Cohen's kappa", kappa) + "</div>")
            if a.n < 10:
                out.append('<p class="note">Fewer than 10 reviews: treat these numbers as a rough sign only.</p>')
            out.append(table(["criterion", "exact agreement", "mean |difference|"],
                             [[cid, f"{100 * m['exact']:.0f}%", f"{m['mean_abs_diff']:.2f}"]
                              for cid, m in a.criteria.items()], numeric=(1, 2)))
        out.append("</article>")
    out.append("</section>")
    return "".join(out)


def section_experiments(conn: sqlite3.Connection, tests: list[dict], replays: list[dict],
                        chosen: list[tuple[str, str]] | None) -> str:
    from .compare import compare, prompt_diff

    out = ['<section id="experiments"><h2>Experiments</h2>']
    if not tests:
        out.append('<p class="empty">No experiments yet: run <code>agent-eval-loop experiment run</code>.</p>')
    else:
        rows = []
        for t in reversed(tests):
            v = t["variant"]
            what = ", ".join(x for x in [
                f"prompt {v['prompt_hash'][:8]}" if v.get("prompt_hash") else "",
                f"model {v['model']}" if v.get("model") else "",
                (f"code {v['code']['commit']}" + ("+" if v["code"]["dirty"] else "")) if v.get("code") else ""] if x)
            rows.append([e(t["name"]), e(f"{t['dataset']} @ {(t['dataset_hash'] or '')[:8]}"), e(t["label"]),
                         e(what or "—"), e(f"×{t['repetitions']}"),
                         f'{e(pct(t["passed"], t["results"]))} <span class="dim">{t["passed"]}/{t["results"]}</span>',
                         e(t["created_at"][:16].replace("T", " "))])
        out.append(table(["experiment", "dataset", "variant", "what changed", "repeats", "passed", "when"],
                         rows, raw=True, numeric=(4, 5)))
    for before, after in comparison_pairs(tests, chosen):
        c = compare(conn, before, after)
        out.append(f'<article class="card"><h3>{e(before)} → {e(after)}</h3>'
                   f'<p class="sub">Pass rate per category, mean over cases; 95% paired-bootstrap interval.</p>')
        rows = [(x.category, x.before, x.after, x.verdict) for x in c.categories + [c.overall]]
        out.append(dumbbell(rows, f"before and after, {before} to {after}"))
        out.append(table_view(["category", "cases", "before", "after", "change", "95% interval", "verdict"],
                              [[x.category, str(x.cases), pct(x.before, 1), pct(x.after, 1),
                                f"{100 * x.diff:+.0f}", f"[{100 * x.low:+.0f}, {100 * x.high:+.0f}]", x.verdict]
                               for x in c.categories + [c.overall]], numeric=(1, 2, 3, 4)))
        if c.broke:
            out.append(f'<p>{status_badge(False, bad=f"{len(c.broke)} regression(s)")}</p>'
                       + table(["case", "category", "before", "after"],
                               [[x.case_id, x.category, pct(x.before, 1), pct(x.after, 1)] for x in c.broke],
                               numeric=(2, 3)))
        else:
            out.append(f'<p>{status_badge(True, good="no regression: no case got worse")}</p>')
        if c.fixed:
            out.append(f'<details><summary>Fixed: {len(c.fixed)} case(s)</summary>'
                       + table(["case", "category", "before", "after"],
                               [[x.case_id, x.category, pct(x.before, 1), pct(x.after, 1)] for x in c.fixed],
                               numeric=(2, 3)) + "</details>")
        diff = prompt_diff(c.before, c.after)
        if diff:
            lines = "".join(
                f'<span class="{"add" if l.startswith("+") and not l.startswith("+++") else "del" if l.startswith("-") and not l.startswith("---") else ""}">{e(l)}</span>'
                for l in diff.splitlines(keepends=True))
            out.append(f'<details><summary>Prompt change</summary><pre class="diff">{lines}</pre></details>')
        failed = conn.execute(
            "SELECT case_id, repetition, detail FROM experiment_results WHERE experiment_id = ? AND passed = 0"
            " ORDER BY case_id, repetition LIMIT 30", (c.after["id"],)).fetchall()
        if failed:
            from .experiments import failure_reason
            out.append(f'<details><summary>Still failing in {e(after)}: {len(failed)}</summary>'
                       + table(["case", "rep", "why"],
                               [[f["case_id"], str(f["repetition"]), failure_reason(f)] for f in failed],
                               numeric=(1,)) + "</details>")
        out.append("</article>")
    if replays:
        out.append('<h3 class="top-gap">Model replays</h3><p class="sub">Recorded LLM calls sent to other '
                   'models (<code>compare-models</code>). Tools were not run again.</p>')
        out.append(table(["replay", "model", "calls", "errors", "passed", "mean latency", "tokens per call"],
                         [[r["name"], r["model"], str(r["results"]), str(r["errors"]),
                           (f"{r['passed']}/{r['results']} (judge {r['rubric']})" if r["rubric"]
                            else f"{r['passed']}/{r['results']} without error"),
                           "—" if r["latency"] is None else f"{r['latency']:.0f} ms",
                           "—" if r["tokens"] is None else f"{r['tokens']:.0f}"] for r in replays],
                         numeric=(2, 3, 5, 6)))
    out.append("</section>")
    return "".join(out)


def section_failing(runs: list[dict]) -> str:
    out = [f'<section id="failing"><h2>Failing runs</h2><p class="sub">The {FAILING_RUNS} most recent '
           'production runs that a check, the judge or a person failed.</p>']
    if not runs:
        out.append('<p class="empty">None.</p>')
    for r in runs:
        reasons = "".join(f'<li><span class="scorer">{e(s)}</span> {e(why)}</li>' for s, why in r["reasons"])
        answer = r["output"]
        try:
            answer = json.loads(answer) if answer is not None else None
        except ValueError:
            pass
        answer_text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        out.append(
            f'<details class="run"><summary>{status_badge(False)} <code>{e(r["id"][:8])}</code> '
            f'<span class="dim">{e(r["capability"] or "—")}</span> {e((r["intent"] or "(no request)")[:120])}'
            f'</summary><div class="run-body"><ul class="reasons">{reasons}</ul>'
            f'<p><strong>Answer</strong></p><blockquote>{e((answer_text or "(nothing delivered)")[:2000])}</blockquote>'
            f'<pre class="tree">{e(r["tree"])}</pre></div></details>')
    out.append("</section>")
    return "".join(out)


# --- page ---------------------------------------------------------------------------------

CSS = """
.viz-root{color-scheme:light;--surface-1:#ffffff;--page:#f9f9f9;--text-primary:#191919;--text-secondary:#666666;
--grid:#e7e7e7;--axis:#c2c2c2;--border:rgba(11,11,11,.10);--series-1:#257de0;--track:#cce3fd;
--before:#84b9f3;--after:#1b64be;--good:#0aac23;--good-text:#006c10;--critical:#dc3c3d;--add:#e6f4e8;--del:#fdeaea}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface-1:#191919;--page:#0b0b0b;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;
--border:rgba(255,255,255,.10);--series-1:#338ced;--track:#0e3d7e;--before:#1757ac;--after:#6aabf1;
--good:#0aac23;--good-text:#53c556;--critical:#dc3c3d;--add:#13301a;--del:#3a1616}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#191919;--page:#0b0b0b;--text-primary:#efefef;
--text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);--series-1:#338ced;
--track:#0e3d7e;--before:#1757ac;--after:#6aabf1;--good:#0aac23;--good-text:#53c556;--critical:#dc3c3d;
--add:#13301a;--del:#3a1616}
*{box-sizing:border-box}
body{margin:0}
.viz-root{min-height:100vh;background:var(--page);color:var(--text-primary);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:32px 24px 64px}
main{max-width:1040px;margin:0 auto}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;margin-bottom:24px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:19px;margin:40px 0 12px}h3{font-size:16px;margin:0 0 4px}
h4{font-size:14px;margin:20px 0 8px}h4.minor{color:var(--text-secondary);font-weight:600}
.sub,.note,.dim,.empty{color:var(--text-secondary)}.sub{margin:0 0 12px}.note{font-size:13px}
nav a{color:var(--text-secondary);margin-right:16px;text-decoration:none}nav a:hover{color:var(--text-primary)}
button.theme{font:inherit;font-size:13px;background:var(--surface-1);color:var(--text-primary);
border:1px solid var(--border);border-radius:8px;padding:6px 12px;cursor:pointer}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:12px 0}
.stat{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:14px 16px}
.stat-label{font-size:13px;color:var(--text-secondary)}.stat-value{font-size:26px;font-weight:600;line-height:1.3}
.stat-note{font-size:12px;color:var(--text-secondary);overflow-wrap:anywhere}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:20px;margin:16px 0}
.meter-list{display:grid;gap:6px}
.meter-row{display:grid;grid-template-columns:minmax(120px,180px) 1fr minmax(90px,auto);gap:12px;align-items:center;
border-radius:6px;padding:2px 4px}
.meter-row:hover,.meter-row:focus{background:var(--grid);outline:none}
.meter-name{font-size:13px;overflow-wrap:anywhere}.meter-figure{font-size:13px;color:var(--text-secondary);
font-variant-numeric:tabular-nums;text-align:right}
.meter-track{height:8px;border-radius:4px;background:var(--track);overflow:hidden}
.meter-fill{display:block;height:100%;border-radius:4px;background:var(--series-1)}
@media (max-width:560px){.meter-row{grid-template-columns:1fr auto}.meter-track{grid-column:1/-1;order:3}}
.chart-scroll{overflow-x:auto}
svg.chart{max-width:100%;min-width:480px;height:auto;display:block;margin:8px 0;overflow:visible}
.chart .grid{stroke:var(--grid);stroke-width:1}.chart .axis{stroke:var(--axis);stroke-width:1}
.chart .tick,.chart .label,.chart .value{fill:var(--text-secondary);font-size:12px;font-variant-numeric:tabular-nums}
.chart .label{fill:var(--text-primary)}.chart .value{fill:var(--text-primary)}
.chart .series-1{fill:var(--series-1)}.chart .hit{fill:transparent}
.chart .mark-line{stroke:var(--text-secondary);stroke-width:1}
.chart .connector{stroke:var(--axis);stroke-width:2;stroke-linecap:round}
.chart .before{fill:var(--before);stroke:var(--surface-1);stroke-width:2}
.chart .after{fill:var(--after);stroke:var(--surface-1);stroke-width:2}
.chart .row:hover .hit,.chart .row:focus .hit{fill:var(--grid)}.chart .row{outline:none}
.chart path.series-1:hover,.chart path.series-1:focus{opacity:.8;outline:none}
.legend{display:flex;gap:16px;font-size:13px;color:var(--text-secondary);margin-top:8px}
.legend .key{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.legend .key.before{background:var(--before)}.legend .key.after{background:var(--after)}
.table-wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--grid);vertical-align:top;overflow-wrap:anywhere}
th{color:var(--text-secondary);font-weight:600}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
details{margin:8px 0}summary{cursor:pointer;color:var(--text-secondary);font-size:13px}
details[open]>summary{margin-bottom:6px}
.badge{display:inline-flex;gap:4px;align-items:center;font-size:12px;font-weight:600;border-radius:999px;
padding:1px 8px;border:1px solid currentColor}
.badge.good{color:var(--good-text)}.badge.critical{color:var(--critical)}
details.run{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:10px 14px}
details.run summary{color:var(--text-primary);font-size:14px}
.run-body{padding:4px 0 2px}.reasons{margin:6px 0;padding-left:18px}.scorer{color:var(--text-secondary);
font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;margin-right:6px}
blockquote{margin:4px 0 10px;padding:8px 12px;border-left:2px solid var(--axis);color:var(--text-primary)}
pre{font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--page);border:1px solid var(--border);
border-radius:8px;padding:10px 12px;overflow-x:auto;white-space:pre}
pre.diff span{display:block}pre.diff .add{background:var(--add)}pre.diff .del{background:var(--del)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.92em}
.top-gap{margin-top:28px}
footer{margin-top:48px;font-size:12px;color:var(--text-secondary)}
#tip{position:fixed;pointer-events:none;z-index:10;background:var(--surface-1);color:var(--text-primary);
border:1px solid var(--border);border-radius:8px;padding:6px 10px;font-size:13px;font-weight:600;
box-shadow:0 4px 16px rgba(0,0,0,.12);display:none;max-width:320px}
@media print{button.theme,nav{display:none}.viz-root{background:#fff}}
"""

JS = """
(function(){
  var root=document.documentElement, btn=document.getElementById('theme');
  function label(){var t=root.getAttribute('data-theme');btn.textContent=t==='dark'?'Light':t==='light'?'Dark':
    (matchMedia('(prefers-color-scheme: dark)').matches?'Light':'Dark');}
  btn.addEventListener('click',function(){var dark=root.getAttribute('data-theme')==='dark'||
    (!root.getAttribute('data-theme')&&matchMedia('(prefers-color-scheme: dark)').matches);
    root.setAttribute('data-theme',dark?'light':'dark');label();});
  label();
  var tip=document.getElementById('tip');
  function show(el,x,y){tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
    var w=tip.offsetWidth,h=tip.offsetHeight;tip.style.left=Math.min(x+14,innerWidth-w-8)+'px';
    tip.style.top=Math.max(8,y-h-10)+'px';}
  function hide(){tip.style.display='none';}
  document.querySelectorAll('[data-tip]').forEach(function(el){
    el.addEventListener('pointermove',function(ev){show(el,ev.clientX,ev.clientY);});
    el.addEventListener('pointerleave',hide);
    el.addEventListener('focus',function(){var r=el.getBoundingClientRect();show(el,r.left+r.width/2,r.top);});
    el.addEventListener('blur',hide);
  });
})();
"""


def build(project: Project, conn: sqlite3.Connection, *,
          compare_pairs: list[tuple[str, str]] | None = None) -> str:
    rubrics = _rubric_bodies(conn)
    caps = capabilities(conn, rubrics)
    tests, replays = experiment_rows(conn)
    failing = failing_runs(conn)
    body = (section_overview(conn, caps, tests) + section_capabilities(conn, caps)
            + section_experiments(conn, tests, replays, compare_pairs) + section_failing(failing))
    generated = now()[:19].replace("T", " ")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:">
<title>agent-eval-loop report: {e(project.name)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="viz-root"><main>
<header><div><h1>{e(project.name)}</h1>
<p class="sub">agent-eval-loop report · generated {e(generated)} · nothing on this page loads from the network</p>
<nav><a href="#overview">Overview</a><a href="#capabilities">Scores</a><a href="#experiments">Experiments</a><a href="#failing">Failing runs</a></nav></div>
<button class="theme" id="theme" type="button">Dark</button></header>
{body}
<footer>agent-eval-loop {e(__version__)} · project {e(project.id)} · this file holds requests and answers
(redacted when recorded): share it like the database.</footer>
</main><div id="tip" role="tooltip"></div></div>
<script>{JS}</script>
</body>
</html>
"""
