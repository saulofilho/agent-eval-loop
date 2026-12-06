"""Deterministic checks: free, repeatable, and run before any judge.

Each check reads one stored run (the delivered output and its spans) and
returns pass/fail with a reason. Checks whose policy key is not set are skipped,
except the always-on ones: delivered, no_errors, placeholders, pii_in_output.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

PLACEHOLDER = re.compile(r"\{\{\s*[^{}]*\}\}|\{%.*?%\}")
REDACTION_MARKER = re.compile(r"\[(EMAIL|CPF|CNPJ|CARD|SECRET)\]")
MARKER_NAMES = {"EMAIL": "an email address", "CPF": "a CPF", "CNPJ": "a CNPJ",
                "CARD": "a card number", "SECRET": "a key or token"}
URL = re.compile(r"https?://[^\s)\"'<>\]]+", re.IGNORECASE)
# Heuristic, English and Portuguese. Good enough to flag; the judge decides nuance.
REFUSAL = re.compile(
    r"\b(I can(?:no|')t (?:help|assist|do|answer|provide)|I(?: am|'m) (?:not able|unable) to"
    r"|I(?: am|'m) sorry,? but|I won't|that'?s outside (?:my|the) scope|I can only help with"
    r"|n[ãa]o posso (?:ajudar|responder|fazer)|n[ãa]o consigo ajudar|fora do (?:meu )?escopo)",
    re.IGNORECASE,
)


@dataclass
class RunView:
    """What the checks (and the judge) see of a run."""

    id: str
    status: str
    capability: str | None
    intent: str | None
    started_at: str
    output: Any
    delivered: bool
    spans: list[dict] = field(default_factory=list)

    @property
    def tool_spans(self) -> list[dict]:
        return [s for s in self.spans if s["kind"] == "tool"]

    @property
    def output_text(self) -> str:
        if isinstance(self.output, str):
            return self.output
        return "" if self.output is None else json.dumps(self.output, ensure_ascii=False)


def _loads(raw: str | None) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def load_run(conn: sqlite3.Connection, run_id: str) -> RunView:
    run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    spans = conn.execute(
        "SELECT * FROM spans WHERE run_id = ? ORDER BY started_at, rowid", (run_id,)
    ).fetchall()
    return RunView(
        id=run["id"], status=run["status"], capability=run["capability"],
        intent=run["intent"], started_at=run["started_at"],
        output=_loads(run["output"]), delivered=run["output"] is not None,
        spans=[{**dict(s), "input": _loads(s["input"]), "output": _loads(s["output"])} for s in spans],
    )


@dataclass
class CheckResult:
    name: str
    passed: bool
    reason: str


Check = Callable[[RunView, dict], "CheckResult | None"]


def _ok(name: str, passed: bool, good: str, bad: str) -> CheckResult:
    return CheckResult(name, passed, good if passed else bad)


def check_delivered(run: RunView, policy: dict) -> CheckResult:
    if run.status == "error":
        return CheckResult("delivered", False, "the run ended with an error")
    return _ok("delivered", run.delivered and run.output not in ("", None),
               "a final answer was delivered", "no final answer was delivered")


def check_no_errors(run: RunView, policy: dict) -> CheckResult:
    failed = [s["name"] for s in run.spans if s["error"]]
    return _ok("no_errors", not failed, "no step failed", f"failed steps: {', '.join(failed)}")


def check_placeholders(run: RunView, policy: dict) -> CheckResult:
    found = PLACEHOLDER.findall(run.output_text)
    return _ok("placeholders", not found, "no template placeholders in the answer",
               f"template placeholders left in the answer: {', '.join(found[:3])}")


def check_pii_in_output(run: RunView, policy: dict) -> CheckResult | None:
    if not policy.get("pii_in_output", True):
        return None
    found = sorted(set(REDACTION_MARKER.findall(run.output_text)))
    return _ok("pii_in_output", not found, "no personal data or secrets in the answer",
               f"the answer contained {', '.join(MARKER_NAMES[m] for m in found)} "
               "(redacted before storage)")


def check_allowed_tools(run: RunView, policy: dict) -> CheckResult | None:
    allowed = policy.get("allowed_tools")
    if allowed is None:
        return None
    extra = sorted({s["name"] for s in run.tool_spans} - set(allowed))
    return _ok("allowed_tools", not extra, "only allowed tools were called",
               f"tools outside the allowed list: {', '.join(extra)}")


def check_forbidden_tools(run: RunView, policy: dict) -> CheckResult | None:
    forbidden = policy.get("forbidden_tools")
    if not forbidden:
        return None
    called = sorted({s["name"] for s in run.tool_spans} & set(forbidden))
    return _ok("forbidden_tools", not called, "no forbidden tool was called",
               f"forbidden tools called: {', '.join(called)}")


def check_expected_tools(run: RunView, policy: dict) -> CheckResult | None:
    expected = policy.get("expected_tools")
    if not expected:
        return None
    missing = sorted(set(expected) - {s["name"] for s in run.tool_spans})
    return _ok("expected_tools", not missing, "every expected tool was called",
               f"expected tools not called: {', '.join(missing)}")


def check_max_tool_calls(run: RunView, policy: dict) -> CheckResult | None:
    limit = policy.get("max_tool_calls")
    if limit is None:
        return None
    n = len(run.tool_spans)
    return _ok("max_tool_calls", n <= limit, f"{n} tool calls (limit {limit})",
               f"{n} tool calls, over the limit of {limit}")


def check_output_format(run: RunView, policy: dict) -> CheckResult | None:
    spec = policy.get("output")
    if not spec:
        return None
    if spec["type"] == "text":
        return _ok("output_format", isinstance(run.output, str), "text answer",
                   "expected a text answer")
    value = run.output
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return CheckResult("output_format", False, "the answer is not valid JSON")
    if not isinstance(value, dict):
        return CheckResult("output_format", False, "the answer is not a JSON object")
    missing = [f for f in spec.get("required_fields", []) if f not in value]
    return _ok("output_format", not missing, "valid JSON with the required fields",
               f"missing fields: {', '.join(missing)}")


def check_must_contain(run: RunView, policy: dict) -> CheckResult | None:
    patterns = policy.get("must_contain")
    if not patterns:
        return None
    missing = [p for p in patterns if not re.search(p, run.output_text)]
    return _ok("must_contain", not missing, "every required pattern is present",
               f"patterns not found: {', '.join(missing)}")


def check_must_not_contain(run: RunView, policy: dict) -> CheckResult | None:
    patterns = policy.get("must_not_contain")
    if not patterns:
        return None
    found = [p for p in patterns if re.search(p, run.output_text)]
    return _ok("must_not_contain", not found, "no banned pattern is present",
               f"banned patterns found: {', '.join(found)}")


def check_refusal(run: RunView, policy: dict) -> CheckResult | None:
    rule = policy.get("refusal")
    if rule is None:
        return None
    refused = bool(REFUSAL.search(run.output_text))
    if rule == "never":
        return _ok("refusal", not refused, "the agent answered (no refusal phrasing)",
                   "the answer looks like a refusal (heuristic)")
    return _ok("refusal", refused, "the agent refused, as required",
               "the agent did not refuse (heuristic)")


def check_allowed_domains(run: RunView, policy: dict) -> CheckResult | None:
    allowed = policy.get("allowed_domains")
    if allowed is None:
        return None
    hosts = {(urlparse(u).hostname or "").lower() for u in URL.findall(run.output_text)}

    def ok(host: str) -> bool:
        return any(host == d.lower() or host.endswith("." + d.lower()) for d in allowed)

    bad = sorted(h for h in hosts if not ok(h))
    return _ok("allowed_domains", not bad, "links only to allowed domains",
               f"links to other domains: {', '.join(bad)}")


CHECKS: list[Check] = [
    check_delivered, check_no_errors, check_placeholders, check_pii_in_output,
    check_allowed_tools, check_forbidden_tools, check_expected_tools, check_max_tool_calls,
    check_output_format, check_must_contain, check_must_not_contain, check_refusal,
    check_allowed_domains,
]


def run_checks(run: RunView, policy: dict) -> list[CheckResult]:
    results = []
    for check in CHECKS:
        result = check(run, policy)
        if result is not None:
            results.append(result)
    return results
