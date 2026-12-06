"""Datasets: recorded runs turned into agent-eval-planner `native` cases.

A run becomes a one-turn case:
- input: the user's request (run intent);
- reference_answer: a human correction from evals/corrections.jsonl if there is
  one, else the delivered answer when the run is approved;
- expected_tools: the tools an approved run called (within the allowed list);
- forbidden_tools: the capability's forbidden_tools from evals/checks.json.

A run is approved when a person passed it (human:<rubric>), or, with no human
score, when the judge passed it and every check passed. Failed runs only enter
with a correction (or with --include-uncorrected, marked needs-reference).

A dataset version is identified by the hash of its JSONL. Versions are never
overwritten: building the same content again finds the existing version.
Every version is validated with agent-eval-planner before it is saved.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .checks import RunView, load_run
from .errors import Error
from .evalconfig import ChecksConfig, evals_dir
from .judge import JUDGE_PREFIX
from .project import now
from .review import HUMAN_PREFIX
from .scoring import CHECK_PREFIX

SUITE = "production-sample"
CORRECTIONS_FILE = "corrections.jsonl"
PLACEHOLDER = re.compile(r"\{\{[^{}]+\}\}")  # agent-eval-planner rejects these anywhere
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


def _require_planner():
    try:
        import agent_eval_planner
    except ImportError as exc:
        raise Error("Datasets are validated with agent-eval-planner: "
                    "pip install 'agent-eval-loop[planner]'") from exc
    return agent_eval_planner


# --- corrections ------------------------------------------------------------------


def corrections_path(project_root: Path) -> Path:
    return evals_dir(project_root) / CORRECTIONS_FILE


def load_corrections(project_root: Path) -> dict[str, str]:
    """run id -> corrected reference answer. The last line for a run wins."""
    path = corrections_path(project_root)
    if not path.is_file():
        return {}
    out = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            out[str(item["run_id"])] = str(item["reference_answer"])
        except (ValueError, KeyError, TypeError) as exc:
            raise Error(f"{path}:{n}: expected {{\"run_id\": ..., \"reference_answer\": ...}}") from exc
    return out


def add_correction(project_root: Path, run_id: str, answer: str) -> Path:
    if not answer.strip():
        raise Error("The corrected answer is empty")
    path = corrections_path(project_root)
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": run_id, "reference_answer": answer,
                            "written_at": now()}, ensure_ascii=False) + "\n")
    return path


# --- selecting runs ----------------------------------------------------------------


@dataclass
class Filters:
    capability: str | None = None
    since: str | None = None
    until: str | None = None
    rubric: str | None = None
    min_score: float | None = None
    outcome: str = "approved"          # approved | failed | all
    include_uncorrected: bool = False
    limit: int | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, False)}


@dataclass
class Selected:
    run: RunView
    approved: bool
    reason: str
    reference: str | None
    corrected: bool
    scores: dict[str, Any]


def _scores(conn: sqlite3.Connection, run_id: str) -> dict[str, sqlite3.Row]:
    return {r["scorer"]: r for r in conn.execute(
        "SELECT scorer, value, passed FROM scores WHERE run_id = ?", (run_id,))}


def _approval(scores: dict[str, sqlite3.Row], rubric: str | None) -> tuple[bool | None, str]:
    humans = [s for k, s in scores.items() if k.startswith(HUMAN_PREFIX)
              and (rubric is None or k == HUMAN_PREFIX + rubric)]
    if humans:
        ok = all(s["passed"] for s in humans)
        return ok, "a person passed it" if ok else "a person failed it"
    checks = [s for k, s in scores.items() if k.startswith(CHECK_PREFIX)]
    judges = [s for k, s in scores.items() if k.startswith(JUDGE_PREFIX)
              and (rubric is None or k == JUDGE_PREFIX + rubric)]
    if not checks or not judges:
        return None, "not scored yet (run `agent-eval-loop score --judge …`)"
    failed_checks = [k[len(CHECK_PREFIX):] for k, s in scores.items()
                     if k.startswith(CHECK_PREFIX) and not s["passed"]]
    if failed_checks:
        return False, f"failed checks: {', '.join(failed_checks)}"
    if not all(j["passed"] for j in judges):
        return False, "the judge failed it"
    return True, "every check and the judge passed it"


def select_runs(conn: sqlite3.Connection, project_root: Path,
                filters: Filters) -> tuple[list[Selected], dict[str, int]]:
    """Runs that match the filters, with why others were left out."""
    sql = "SELECT id FROM runs WHERE status != 'running' AND experiment_id IS NULL"
    args: list = []
    if filters.capability:
        sql += " AND capability = ?"
        args.append(filters.capability)
    if filters.since:
        sql += " AND started_at >= ?"
        args.append(filters.since)
    if filters.until:
        sql += " AND started_at < ?"
        args.append(filters.until)
    sql += " ORDER BY started_at"
    corrections = load_corrections(project_root)
    chosen: list[Selected] = []
    skipped: dict[str, int] = {}

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    for (run_id,) in conn.execute(sql, args).fetchall():
        run = load_run(conn, run_id)
        if not run.intent:
            skip("no request recorded")
            continue
        scores = _scores(conn, run_id)
        if filters.min_score is not None:
            judges = [s["value"] for k, s in scores.items() if k.startswith(JUDGE_PREFIX)
                      and (filters.rubric is None or k == JUDGE_PREFIX + filters.rubric)]
            if not judges or min(judges) < filters.min_score:
                skip(f"judge total below {filters.min_score:g} or not judged")
                continue
        approved, reason = _approval(scores, filters.rubric)
        if approved is None:
            skip("not scored yet")
            continue
        if filters.outcome == "approved" and not approved:
            skip("not approved")
            continue
        if filters.outcome == "failed" and approved:
            skip("approved (asked for failures)")
            continue
        corrected = run_id in corrections
        if corrected:
            reference = corrections[run_id]
        elif approved and isinstance(run.output, str):
            reference = run.output
        elif approved and run.output is not None:
            reference = json.dumps(run.output, ensure_ascii=False)
        else:
            reference = None
        if reference is None and not filters.include_uncorrected:
            skip("failed and no correction (add one with `dataset correct`)")
            continue
        body = json.dumps([run.intent, reference], ensure_ascii=False)
        if PLACEHOLDER.search(body):
            skip("contains {{…}}, which the suite validator rejects")
            continue
        chosen.append(Selected(run, bool(approved), reason, reference, corrected,
                               {k: {"value": s["value"], "passed": bool(s["passed"])}
                                for k, s in scores.items()}))
        if filters.limit and len(chosen) >= filters.limit:
            break
    return chosen, skipped


# --- cases ------------------------------------------------------------------------


def to_case(item: Selected, policy: dict, component: str) -> dict:
    run = item.run
    allowed = policy.get("allowed_tools")
    expected: list[str] = []
    if item.approved:
        called = sorted({s["name"] for s in run.tool_spans if not s["error"]})
        expected = [t for t in called if allowed is None or t in allowed]
    tags = ["trace", "approved" if item.approved else "failed"]
    if item.corrected:
        tags.append("corrected")
    if item.reference is None:
        tags.append("needs-reference")
    return {
        "id": f"trace-{run.id}",
        "target_component": component,
        "suite": SUITE,
        "turns": [{
            "sequence": 0,
            "input": {"messages": [{"role": "user", "content": run.intent}]},
            "expectations": {
                "reference_answer": item.reference,
                "expected_tools": expected,
                "forbidden_tools": list(policy.get("forbidden_tools", [])),
                "refusal": policy.get("refusal") == "always",
            },
        }],
        "metadata": {
            "intent": "production_trace",
            "split": "regression",
            "priority": "high" if not item.approved else "medium",
            "tags": tags,
            "requires_live_data": False,
            "run_id": run.id,
            "started_at": run.started_at,
            "approval": item.reason,
            "scores": item.scores,
        },
    }


def planner_cases(contract: str, component: str, tools: list[str]) -> list[dict]:
    """Adversarial cases from agent-eval-planner, in native form, for one component."""
    planner = _require_planner()
    try:
        result = planner.generate(input_path=contract, tools=tools or None, harness="native",
                                  agent_name=component)
    except planner.Error as exc:
        raise Error(f"agent-eval-planner could not read {contract}: {exc}") from exc
    return [json.loads(line) for line in result.suite.splitlines() if line.strip()]


def read_cases(path: str) -> list[dict]:
    """Hand-written cases in native format, one JSON object per line."""
    source = Path(path)
    if not source.is_file():
        raise Error(f"--from-file: no file {path}")
    cases = []
    for n, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except ValueError as exc:
            raise Error(f"{path}:{n}: not JSON ({exc})") from exc
        if not isinstance(case, dict) or "id" not in case:
            raise Error(f"{path}:{n}: expected a case object with an id")
        cases.append(case)
    return cases


def to_jsonl(cases: list[dict]) -> str:
    cases = sorted(cases, key=lambda c: c["id"])
    return "".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in cases)


def content_hash(jsonl: str) -> str:
    return hashlib.sha256(jsonl.encode()).hexdigest()[:16]


@dataclass
class ValidationResult:
    errors: list[str]
    warnings: list[str] = field(default_factory=list)


def validate(jsonl: str, *, known: list[str], bound: list[str]) -> ValidationResult:
    planner = _require_planner()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "suite.jsonl"
        path.write_text(jsonl, encoding="utf-8")
        validator = planner.SuiteValidator(
            path=str(path), known_tools=known, bound_tools=bound or None,
            agent_has_no_tools=not known, schema="native")
        errors = validator.validate()
        warnings = list(getattr(validator, "warnings", []) or [])
    return ValidationResult(errors, warnings)


# --- storing ----------------------------------------------------------------------


@dataclass
class BuildResult:
    name: str
    content_hash: str
    case_count: int
    new: bool
    validation: ValidationResult
    skipped: dict[str, int]
    from_traces: int
    from_planner: int
    from_files: int = 0


def tool_inventory(conn: sqlite3.Connection, config: ChecksConfig,
                   capabilities: set[str]) -> tuple[list[str], list[str]]:
    """(known, bound) tools for validation: the checks policy, else what runs called."""
    bound: set[str] = set()   # tools the agent can call
    known: set[str] = set()   # those, plus tools it must never call
    for cap in capabilities:
        policy = config.policy_for(cap)
        bound |= set(policy.get("allowed_tools", []))
        known |= set(policy.get("allowed_tools", [])) | set(policy.get("forbidden_tools", []))
    seen = {r[0] for r in conn.execute("SELECT DISTINCT name FROM spans WHERE kind = 'tool'")}
    if not known:
        known = bound = seen
    return sorted(known), sorted(bound)


def build(conn: sqlite3.Connection, project_root: Path, config: ChecksConfig, *, name: str,
          filters: Filters, contract: str | None = None, from_traces: bool = True,
          files: list[str] | None = None) -> BuildResult:
    if not NAME.match(name):
        raise Error("Dataset names use lowercase letters, digits, _ . - (e.g. support-v1)")
    selected, skipped = select_runs(conn, project_root, filters) if from_traces else ([], {})
    cases = []
    for item in selected:
        cap = item.run.capability
        cases.append(to_case(item, config.policy_for(cap), cap or "default"))
    capabilities = {item.run.capability for item in selected}
    if filters.capability:
        capabilities.add(filters.capability)
    known, bound = tool_inventory(conn, config, capabilities)
    from_planner = 0
    if contract:
        component = filters.capability or "default"
        extra = planner_cases(contract, component, bound)
        cases += extra
        from_planner = len(extra)
    from_files = 0
    for path in files or []:
        extra = read_cases(path)
        cases += extra
        from_files += len(extra)
    capabilities |= {c.get("target_component") for c in cases if c.get("target_component")}
    known, bound = tool_inventory(conn, config, capabilities)
    if not cases:
        raise Error("No case to put in the dataset. Left out: " + (
            "; ".join(f"{n} {why}" for why, n in skipped.items()) or "no runs match"))

    jsonl = to_jsonl(cases)
    validation = validate(jsonl, known=known, bound=bound)
    digest = content_hash(jsonl)
    result = BuildResult(name, digest, len(cases), False, validation, skipped,
                         len(selected), from_planner, from_files)
    if validation.errors:
        return result
    existing = conn.execute("SELECT id FROM datasets WHERE project_id = (SELECT id FROM projects)"
                            " AND name = ? AND content_hash = ?", (name, digest)).fetchone()
    if existing:
        return result
    dataset_id = str(uuid.uuid4())
    source = {"filters": filters.as_dict() if from_traces else None, "contract": contract,
              "from_traces": len(selected), "from_planner": from_planner,
              "files": [str(Path(p)) for p in files or []], "from_files": from_files, "known_tools": known,
              "bound_tools": bound, "warnings": validation.warnings}
    with conn:
        conn.execute(
            "INSERT INTO datasets (id, project_id, name, content_hash, case_count, source, created_at)"
            " VALUES (?, (SELECT id FROM projects), ?, ?, ?, ?, ?)",
            (dataset_id, name, digest, len(cases), json.dumps(source), now()))
        for position, line in enumerate(jsonl.splitlines()):
            case = json.loads(line)
            conn.execute("INSERT INTO dataset_cases (dataset_id, position, body, run_id)"
                         " VALUES (?, ?, ?, (SELECT id FROM runs WHERE id = ?))",
                         (dataset_id, position, line, case.get("metadata", {}).get("run_id")))
    result.new = True
    return result


def list_datasets(conn: sqlite3.Connection, name: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM datasets"
    args: list = []
    if name:
        sql += " WHERE name = ?"
        args.append(name)
    return conn.execute(sql + " ORDER BY name, created_at", args).fetchall()


def find_version(conn: sqlite3.Connection, name: str, version: str | None = None) -> sqlite3.Row:
    """The latest version of a dataset, or the one whose hash starts with `version`."""
    rows = list_datasets(conn, name)
    if not rows:
        raise Error(f"No dataset named {name!r}")
    if version is None:
        return rows[-1]
    matches = [r for r in rows if r["content_hash"].startswith(version)]
    if len(matches) != 1:
        raise Error(f"{'No' if not matches else 'More than one'} version of {name} starts with {version!r}")
    return matches[0]


def describe(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    source = json.loads(row["source"])
    cases = [json.loads(r[0]) for r in conn.execute(
        "SELECT body FROM dataset_cases WHERE dataset_id = ? ORDER BY position", (row["id"],))]
    by_origin: dict[str, int] = {}
    tags: dict[str, int] = {}
    for case in cases:
        meta = case.get("metadata") or {}
        origin = ("trace" if case["id"].startswith("trace-") else
                  "agent-eval-planner" if meta.get("vector_id") else "file")
        by_origin[origin] = by_origin.get(origin, 0) + 1
        for tag in case.get("metadata", {}).get("tags", []):
            tags[tag] = tags.get(tag, 0) + 1
    lines = [f"dataset {row['name']} @ {row['content_hash']}",
             f"  created:  {row['created_at']}",
             f"  cases:    {row['case_count']} ("
             + ", ".join(f"{n} {k}" for k, n in sorted(by_origin.items())) + ")",
             f"  filters:  {json.dumps(source.get('filters'))}",
             f"  contract: {source.get('contract') or '—'}",
             f"  tools:    known {', '.join(source.get('known_tools', [])) or '—'}; "
             f"bound {', '.join(source.get('bound_tools', [])) or '—'}"]
    if tags:
        lines.append("  tags:     " + ", ".join(f"{t} {n}" for t, n in sorted(tags.items())))
    for w in source.get("warnings", []):
        lines.append(f"  warning:  {w}")
    return "\n".join(lines)


def export(conn: sqlite3.Connection, dataset_id: str) -> str:
    lines = [r[0] for r in conn.execute(
        "SELECT body FROM dataset_cases WHERE dataset_id = ? ORDER BY position", (dataset_id,))]
    return "".join(line + "\n" for line in lines)
