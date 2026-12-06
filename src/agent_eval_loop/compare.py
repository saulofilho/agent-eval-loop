"""Before × after: two experiments on the same cases, per category and per case.

Each case's pass rate is the share of its repetitions that passed. The change
in a category is the mean, over its cases, of (after − before), with a 95%
interval from a paired bootstrap over cases (cases are resampled, the pairing
is kept). A category is "better" when the whole interval is above zero,
"worse" when it is below, otherwise "no clear change". With few cases the
interval is wide, and the report says so.

The comparison never changes anything: it only reads stored results.
"""

from __future__ import annotations

import difflib
import json
import random
import sqlite3
from dataclasses import dataclass, field

from .errors import Error
from .experiments import find_experiment, results

RESAMPLES = 2000
FEW_CASES = 5


@dataclass
class CategoryChange:
    category: str
    cases: int
    before: float
    after: float
    low: float
    high: float

    @property
    def diff(self) -> float:
        return self.after - self.before

    @property
    def verdict(self) -> str:
        if self.low == self.high == 0:
            return "same"
        if self.low > 0:
            return "better"
        if self.high < 0:
            return "worse"
        return "no clear change"


@dataclass
class CaseChange:
    case_id: str
    category: str
    before: float
    after: float


@dataclass
class Comparison:
    before: sqlite3.Row
    after: sqlite3.Row
    categories: list[CategoryChange]
    overall: CategoryChange
    fixed: list[CaseChange] = field(default_factory=list)
    broke: list[CaseChange] = field(default_factory=list)
    only_before: list[str] = field(default_factory=list)
    only_after: list[str] = field(default_factory=list)
    cost: dict = field(default_factory=dict)

    @property
    def regressions(self) -> bool:
        return bool(self.broke) or any(c.verdict == "worse" for c in self.categories)


def interval(diffs: list[float], seed: int = 0) -> tuple[float, float]:
    """95% paired-bootstrap interval of the mean difference."""
    if not diffs:
        return 0.0, 0.0
    if len(set(diffs)) == 1:
        return diffs[0], diffs[0]
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(RESAMPLES))
    return means[int(0.025 * RESAMPLES)], means[int(0.975 * RESAMPLES) - 1]


def _rates(rows: list[sqlite3.Row]) -> tuple[dict[str, float], dict[str, str]]:
    passed: dict[str, list[int]] = {}
    cats: dict[str, str] = {}
    for r in rows:
        passed.setdefault(r["case_id"], []).append(r["passed"])
        cats[r["case_id"]] = r["category"]
    return {k: sum(v) / len(v) for k, v in passed.items()}, cats


def _cost(rows: list[sqlite3.Row]) -> dict:
    lat = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    n = len(rows) or 1
    return {"latency_ms": sum(lat) / len(lat) if lat else None,
            "tokens_in": sum(r["tokens_in"] or 0 for r in rows) / n,
            "tokens_out": sum(r["tokens_out"] or 0 for r in rows) / n}


def compare(conn: sqlite3.Connection, before_name: str, after_name: str) -> Comparison:
    before = find_experiment(conn, before_name)
    after = find_experiment(conn, after_name)
    for exp in (before, after):
        if json.loads(exp["variant"]).get("kind") == "replay":
            raise Error(f"{exp['name']} is a model replay: see `agent-eval-loop compare-models`")
    rows_b, rows_a = results(conn, before["id"]), results(conn, after["id"])
    if not rows_b or not rows_a:
        raise Error("Both experiments need results to compare")
    rate_b, cat_b = _rates(rows_b)
    rate_a, cat_a = _rates(rows_a)
    shared = sorted(set(rate_b) & set(rate_a))
    if not shared:
        raise Error(f"{before_name} and {after_name} have no case in common")
    by_cat: dict[str, list[str]] = {}
    for case in shared:
        by_cat.setdefault(cat_a[case], []).append(case)

    def change(name: str, cases: list[str]) -> CategoryChange:
        diffs = [rate_a[c] - rate_b[c] for c in cases]
        low, high = interval(diffs)
        return CategoryChange(name, len(cases), sum(rate_b[c] for c in cases) / len(cases),
                              sum(rate_a[c] for c in cases) / len(cases), low, high)

    comparison = Comparison(
        before, after, [change(cat, cases) for cat, cases in sorted(by_cat.items())],
        change("ALL", shared),
        only_before=sorted(set(rate_b) - set(rate_a)), only_after=sorted(set(rate_a) - set(rate_b)),
        cost={"before": _cost(rows_b), "after": _cost(rows_a)})
    for case in shared:
        item = CaseChange(case, cat_a[case], rate_b[case], rate_a[case])
        if item.after > item.before:
            comparison.fixed.append(item)
        elif item.after < item.before:
            comparison.broke.append(item)
    return comparison


def _pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def _signed(x: float) -> str:
    return f"{100 * x:+.0f}"


def prompt_diff(before: sqlite3.Row, after: sqlite3.Row) -> str | None:
    vb, va = json.loads(before["variant"]), json.loads(after["variant"])
    if vb.get("prompt_text") is None or va.get("prompt_text") is None:
        return None
    if vb["prompt_text"] == va["prompt_text"]:
        return ""
    return "".join(difflib.unified_diff(
        vb["prompt_text"].splitlines(keepends=True), va["prompt_text"].splitlines(keepends=True),
        fromfile=f"{before['name']}: {vb.get('prompt_path') or 'prompt'}",
        tofile=f"{after['name']}: {va.get('prompt_path') or 'prompt'}"))


def format_comparison(c: Comparison, *, show_diff: bool = True) -> str:
    vb, va = json.loads(c.before["variant"]), json.loads(c.after["variant"])
    out = [f"before: {c.before['name']}  ({vb['label']}, {c.before['repetitions']} repeat(s))",
           f"after:  {c.after['name']}  ({va['label']}, {c.after['repetitions']} repeat(s))"]
    if vb["dataset"] != va["dataset"]:
        out.append("  warning: the two experiments ran different dataset versions; "
                   "only shared cases are compared")
    if vb.get("rubric") != va.get("rubric"):
        out.append("  warning: the experiments used different judges; pass rates are not comparable")
    out += ["", f"{'category':<10}{'cases':>6}{'before':>9}{'after':>8}{'change':>9}   95% interval   verdict"]
    for cat in c.categories + [c.overall]:
        span = f"[{_signed(cat.low)}, {_signed(cat.high)}]"
        out.append(f"{cat.category:<10}{cat.cases:>6}{_pct(cat.before):>9}{_pct(cat.after):>8}"
                   f"{_signed(cat.diff):>9}   {span:<14} {cat.verdict}")
    if any(cat.cases < FEW_CASES and cat.verdict == "no clear change" for cat in c.categories):
        out.append(f"  categories with fewer than {FEW_CASES} cases have wide intervals: "
                   "add cases before trusting them")
    out.append("")
    if c.fixed:
        out.append(f"fixed ({len(c.fixed)}):")
        out += [f"  {x.case_id:<40} {x.category:<8} {_pct(x.before)} → {_pct(x.after)}" for x in c.fixed]
    if c.broke:
        out.append(f"REGRESSIONS ({len(c.broke)}):")
        out += [f"  {x.case_id:<40} {x.category:<8} {_pct(x.before)} → {_pct(x.after)}" for x in c.broke]
    if not c.fixed and not c.broke:
        out.append("no case changed")
    if not c.regressions:
        out.append("no regression: no case got worse")
    if c.only_before or c.only_after:
        out.append(f"not compared: {len(c.only_before)} case(s) only before, "
                   f"{len(c.only_after)} only after")
    cb, ca = c.cost["before"], c.cost["after"]
    if cb["latency_ms"] is not None and ca["latency_ms"] is not None:
        out.append(f"per case: latency {cb['latency_ms']:.0f} → {ca['latency_ms']:.0f} ms, tokens "
                   f"{cb['tokens_in'] + cb['tokens_out']:.0f} → {ca['tokens_in'] + ca['tokens_out']:.0f}")
    if show_diff:
        diff = prompt_diff(c.before, c.after)
        if diff:
            out += ["", "prompt change:", diff.rstrip()]
        elif diff == "":
            out += ["", "the prompt is the same in both"]
    return "\n".join(out)
