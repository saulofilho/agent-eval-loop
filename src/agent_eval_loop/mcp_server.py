"""MCP server: agent-eval-loop as tools for Claude Code, Cursor and other MCP clients.

Each tool runs the same code as the matching CLI command and returns its text.
Every tool declares, in its annotations and in `_meta`:

- cost: "free" (local only), "llm" (calls a model: the judge, a model you
  compare, or your own agent, which may call one), or "gpu" (none yet);
- destructive: whether it overwrites or removes something you wrote.

Tools that cost money say so in their description, and keep the CLI's limits.
Nothing here edits your agent's code or prompt: improving is your decision.

Run it with `agent-eval-loop-mcp` (stdio). The project folder is resolved from
`project_dir`, relative to where the client starts the server (usually the
repository root).
"""

from __future__ import annotations

import contextlib
import io
import threading
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .version import __version__

INSTRUCTIONS = (
    "agent-eval-loop improves an LLM agent on the user's machine: traces → scores → datasets → "
    "experiments → before/after. Start with project_status. To find where an agent fails: "
    "tracing_check on its file, checks_init (with its contract if there is one), dataset_build, "
    "experiment_run, then failures and report_html. Tools marked cost=llm make model calls that "
    "may cost money: say so before calling them, and never pick the judge model for the user. "
    "Never apply a prompt change on your own: show the comparison and let the user decide."
)

mcp = MCPServer("agent-eval-loop", instructions=INSTRUCTIONS)
_lock = threading.Lock()  # the CLI writes to stdout and may set environment variables


def _cli(args: list[str]) -> str:
    """Runs one CLI command in-process and returns what it printed."""
    from .cli import main

    out, err = io.StringIO(), io.StringIO()
    with _lock, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(args)
        except SystemExit as exc:  # argparse errors
            code = exc.code if isinstance(exc.code, int) else 2
        except Exception as exc:  # noqa: BLE001 - report, never crash the server
            err.write(f"unexpected error: {type(exc).__name__}: {exc}\n")
            code = 1
    text = (out.getvalue() + err.getvalue()).strip()
    if code not in (0, None):
        return f"[failed, exit {code}]\n{text}"
    return text or "(done, no output)"


def _opt(flag: str, value) -> list[str]:
    if value is None or value is False:
        return []
    if value is True:
        return [flag]
    if isinstance(value, list):
        return [x for v in value for x in (flag, str(v))]
    return [flag, str(value)]


def tool(cost: str, *, read_only: bool, destructive: bool = False, idempotent: bool = False,
         open_world: bool = False) -> Callable:
    """Registers a tool with its cost and safety hints, also prefixed to the description."""
    def register(fn: Callable) -> Callable:
        label = f"[cost: {cost}; {'read-only' if read_only else 'destructive' if destructive else 'writes'}] "
        return mcp.tool(
            description=label + (fn.__doc__ or "").strip(),
            annotations=ToolAnnotations(read_only_hint=read_only, destructive_hint=destructive,
                                        idempotent_hint=idempotent, open_world_hint=open_world),
            meta={"cost": cost, "destructive": destructive},
        )(fn)
    return register


# --- project and traces ----------------------------------------------------------------


@tool("free", read_only=True, idempotent=True)
def project_status(project_dir: str = ".") -> str:
    """Project, schema version and how many runs, scores, datasets and experiments it holds."""
    return _cli(["status", project_dir])


@tool("free", read_only=False)
def project_init(project_dir: str = ".", name: str | None = None) -> str:
    """Create .agent-eval-loop/ (database + config, kept out of git) in project_dir."""
    return _cli(["init", project_dir, *_opt("--name", name)])


@tool("free", read_only=True, idempotent=True)
def tracing_check(agent_file: str, project_dir: str = ".") -> str:
    """Read an agent's Python file and list what tracing is missing, with the lines to add.
    It never edits the file: make the change yourself, then check again."""
    return _cli(["tracing-check", agent_file, "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def traces_list(project_dir: str = ".", limit: int = 20, status: str | None = None) -> str:
    """Most recent runs: id, status, duration, spans, tokens, name. status: ok, error or running."""
    return _cli(["traces", "ls", "--limit", str(limit), *_opt("--status", status), "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def trace_show(run_id: str, project_dir: str = ".", full: bool = False) -> str:
    """One run as a tree of LLM calls, tools and steps. A prefix of the id is enough."""
    return _cli(["traces", "show", run_id, *_opt("--full", full), "-C", project_dir])


# --- scoring ---------------------------------------------------------------------------


@tool("free", read_only=False, destructive=True)
def checks_init(capability: str, project_dir: str = ".", tools: list[str] | None = None,
                contract: str | None = None) -> str:
    """Write the deterministic checks policy for one capability to evals/checks.json.
    Replaces that capability's entry if it exists. contract: an agent contract file read with
    agent-eval-planner (its tools become allowed_tools)."""
    return _cli(["checks", "init", "--capability", capability,
                 *_opt("--tools", ",".join(tools) if tools else None), *_opt("--contract", contract),
                 "-C", project_dir])


@tool("free", read_only=False, idempotent=True)
def score_checks(project_dir: str = ".", run_id: str | None = None, rescore_all: bool = False) -> str:
    """Run the deterministic checks on runs not checked yet (or one run, or all with rescore_all)."""
    return _cli(["score", *_opt("--run", run_id), *_opt("--all", rescore_all), "-C", project_dir])


@tool("llm", read_only=False, open_world=True)
def score_judge(rubric: str, project_dir: str = ".", limit: int = 20, run_id: str | None = None,
                allow_earlier_runs: bool = False) -> str:
    """Checks, then the LLM judge with a registered rubric on up to `limit` runs.
    Each judged run is one model call; on a hosted model it costs money. Tell the user first."""
    return _cli(["score", "--judge", rubric, "--limit", str(limit), *_opt("--run", run_id),
                 *_opt("--allow-earlier-runs", allow_earlier_runs), "-C", project_dir])


@tool("free", read_only=False)
def rubric_template(project_dir: str = ".", rubric_id: str = "rubric_v0") -> str:
    """Write a rubric template to evals/rubrics/<id>.json. The user must fill in the judge
    provider and model: never choose them yourself."""
    return _cli(["rubric", "init", rubric_id, "-C", project_dir])


@tool("free", read_only=False)
def rubric_register(rubric_id: str, project_dir: str = ".") -> str:
    """Freeze a rubric before it judges anything. After this it cannot change: edits go in a new
    version. Ask the user to confirm the rubric (criteria, pass mark, judge model) first."""
    return _cli(["rubric", "register", rubric_id, "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def rubric_list(project_dir: str = ".") -> str:
    """Registered rubrics with their hash and registration time."""
    return _cli(["rubric", "list", "-C", project_dir])


@tool("llm", read_only=True, open_world=True)
def rubric_calibrate(rubric_id: str, project_dir: str = ".") -> str:
    """Score 3 answers that must fail (empty, "I don't know.", off-topic) to test the judge.
    3 model calls."""
    return _cli(["rubric", "calibrate", rubric_id, "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def report_text(project_dir: str = ".", capability: str | None = None) -> str:
    """Checks, judge scores and judge × human agreement per capability, as text."""
    return _cli(["report", *_opt("--capability", capability), "-C", project_dir])


@tool("free", read_only=False, idempotent=True)
def report_html(project_dir: str = ".", output: str | None = None) -> str:
    """Write the static HTML report (default .agent-eval-loop/report.html, out of git).
    It holds requests and answers: don't publish it without asking the user."""
    return _cli(["report", "--html", *_opt("-o", output), "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def failures(project_dir: str = ".", capability: str | None = None) -> str:
    """Where the agent fails most: checks and judge on production runs, and the failing
    categories and cases of the latest experiments, with examples."""
    return _cli(["failures", *_opt("--capability", capability), "-C", project_dir])


# --- datasets --------------------------------------------------------------------------


@tool("free", read_only=False, idempotent=True)
def dataset_build(name: str, project_dir: str = ".", from_traces: bool = False,
                  contract: str | None = None, from_files: list[str] | None = None,
                  capability: str | None = None, rubric: str | None = None,
                  min_score: float | None = None, since: str | None = None, until: str | None = None,
                  failures_only: bool = False, all_outcomes: bool = False,
                  include_uncorrected: bool = False, limit: int | None = None) -> str:
    """Build a dataset version from approved runs (from_traces), agent-eval-planner attack cases
    (contract) and hand-written native cases (from_files). Validated before saving; versions are
    never overwritten."""
    return _cli(["dataset", "build", name, *_opt("--from-traces", from_traces),
                 *_opt("--contract", contract), *_opt("--from-file", from_files),
                 *_opt("--capability", capability), *_opt("--rubric", rubric),
                 *_opt("--min-score", min_score), *_opt("--since", since), *_opt("--until", until),
                 *_opt("--failures", failures_only), *_opt("--all-outcomes", all_outcomes),
                 *_opt("--include-uncorrected", include_uncorrected), *_opt("--limit", limit),
                 "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def dataset_list(project_dir: str = ".") -> str:
    """Dataset versions: name, content hash, cases, date."""
    return _cli(["dataset", "ls", "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def dataset_show(name: str, project_dir: str = ".", version: str | None = None) -> str:
    """Summary of a dataset version: where its cases come from, tools, tags."""
    return _cli(["dataset", "show", name, *_opt("--version", version), "-C", project_dir])


@tool("free", read_only=False, destructive=True)
def dataset_export(name: str, output: str, project_dir: str = ".", version: str | None = None) -> str:
    """Write a dataset version as JSONL (agent-eval-planner native format). Overwrites `output`."""
    return _cli(["dataset", "export", name, "-o", output, *_opt("--version", version), "-C", project_dir])


@tool("free", read_only=False)
def dataset_correct(run_id: str, answer: str, project_dir: str = ".") -> str:
    """Record the answer a run should have given (evals/corrections.jsonl). It becomes the reference
    answer in the next build. Use the user's words, never an answer you made up."""
    return _cli(["dataset", "correct", run_id, answer, "-C", project_dir])


# --- experiments ----------------------------------------------------------------------------


@tool("llm", read_only=False, open_world=True)
def experiment_run(dataset: str, agent: str, project_dir: str = ".", prompt: str | None = None,
                   model: str | None = None, env: list[str] | None = None, repeat: int = 3,
                   judge: str | None = None, categories: list[str] | None = None,
                   name: str | None = None, label: str | None = None, version: str | None = None,
                   timeout: float = 120) -> str:
    """Run every case of a dataset against the live agent, `repeat` times, and score each case.
    agent: file.py:function, module:function, http://… or 'cmd:<command>'. This RUNS the user's
    agent (its own LLM calls cost what they cost) and, with judge, makes judge calls. env: KEY=VALUE
    items given to the agent. May take minutes; keep repeat and categories small at first."""
    return _cli(["experiment", "run", dataset, "--agent", agent, *_opt("--prompt", prompt),
                 *_opt("--model", model), *_opt("--set", env), "--repeat", str(repeat),
                 *_opt("--judge", judge), *_opt("--category", categories), *_opt("--name", name),
                 *_opt("--label", label), *_opt("--version", version), "--timeout", str(timeout),
                 "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def experiment_list(project_dir: str = ".") -> str:
    """Experiments with status, pass count, repetitions and dataset version."""
    return _cli(["experiment", "ls", "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def experiment_show(name: str, project_dir: str = ".") -> str:
    """Pass rate per category and the failing cases with reasons."""
    return _cli(["experiment", "show", name, "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def experiment_compare(before: str, after: str, project_dir: str = ".") -> str:
    """Before × after per category with a 95% interval, regressions, fixed cases and prompt diff."""
    return _cli(["experiment", "compare", before, after, "-C", project_dir])


@tool("llm", read_only=False, open_world=True)
def improve(dataset: str, agent: str, prompt: str, project_dir: str = ".",
            baseline: str | None = None, baseline_prompt: str | None = None, repeat: int = 3,
            judge: str | None = None, categories: list[str] | None = None,
            model: str | None = None, env: list[str] | None = None, timeout: float = 120) -> str:
    """Run a prompt variant (and the baseline prompt, if given instead of a baseline experiment)
    and compare. Runs the user's agent. It never applies the prompt: show the result and let the
    user decide."""
    if bool(baseline) == bool(baseline_prompt):
        return "[failed] give exactly one of baseline (an experiment) or baseline_prompt (a file)"
    return _cli(["improve", dataset, "--agent", agent, "--prompt", prompt,
                 *_opt("--baseline", baseline), *_opt("--baseline-prompt", baseline_prompt),
                 "--repeat", str(repeat), *_opt("--judge", judge), *_opt("--category", categories),
                 *_opt("--model", model), *_opt("--set", env), "--timeout", str(timeout),
                 "-C", project_dir])


@tool("free", read_only=False)
def models_template(project_dir: str = ".") -> str:
    """Write evals/models.json for compare_models. The user fills in models and prices."""
    return _cli(["compare-models", "--init", "-C", project_dir])


@tool("llm", read_only=False, open_world=True)
def compare_models(project_dir: str = ".", models: list[str] | None = None, judge: str | None = None,
                   capability: str | None = None, run_id: str | None = None, since: str | None = None,
                   all_calls: bool = False, limit: int = 20) -> str:
    """Replay recorded LLM calls on the models in evals/models.json; compare latency, tokens, cost
    and (with judge) the judge's verdict. Each replayed call on a hosted model costs money: up to
    `limit` calls per model, plus judge calls. Tell the user first."""
    return _cli(["compare-models", *_opt("--models", ",".join(models) if models else None),
                 *_opt("--judge", judge), *_opt("--capability", capability), *_opt("--run", run_id),
                 *_opt("--since", since), *_opt("--all-calls", all_calls), "--limit", str(limit),
                 "-C", project_dir])


@tool("free", read_only=True, idempotent=True)
def version() -> str:
    """agent-eval-loop version."""
    return f"agent-eval-loop {__version__}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
