"""Is this agent file traced? A static read of the source, with the fix for each gap.

It never edits the file: it says what is missing and gives the lines to add.
The coding agent (or you) makes the change.
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass
from pathlib import Path

from .errors import Error

SNIPPET = '''import agent_eval_loop as loop

loop.init()   # once, at startup: finds .agent-eval-loop/ (or AGENT_EVAL_LOOP_DIR)

@loop.tool()
def search(query: str) -> list[dict]:
    ...

def handle(question: str) -> str:
    with loop.run("agent", intent=question, capability="answer-customer") as run:
        answer = agent(question)
        run.deliver(answer)
        return answer
'''


@dataclass
class Finding:
    ok: bool
    item: str
    fix: str = ""


def _calls(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute):
                names.add(f.attr)
            elif isinstance(f, ast.Name):
                names.add(f.id)
    return names


def _decorators(tree: ast.AST) -> tuple[int, int]:
    """(functions decorated with tool(), all functions)"""
    tools = total = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            total += 1
            for d in node.decorator_list:
                target = d.func if isinstance(d, ast.Call) else d
                name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
                if name == "tool":
                    tools += 1
    return tools, total


def _imports(tree: ast.AST) -> set[str]:
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def check(path: str, project_found: bool) -> list[Finding]:
    source = Path(path)
    if not source.is_file():
        raise Error(f"No file {path}")
    if source.suffix != ".py":
        return [Finding(False, "not a Python file",
                        "Agents in other languages send OpenTelemetry traces to "
                        "`agent-eval-loop serve` (OTLP/HTTP JSON, port 4318).")]
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    except SyntaxError as exc:
        raise Error(f"{path} does not parse: {exc}") from exc
    mods, calls = _imports(tree), _calls(tree)
    tools, functions = _decorators(tree)
    out = [
        Finding(project_found, "a project (.agent-eval-loop/)", "Create it: `agent-eval-loop init`."),
        Finding("agent_eval_loop" in mods, "imports agent_eval_loop", "Add `import agent_eval_loop as loop`."),
        Finding("init" in calls and "agent_eval_loop" in mods, "calls loop.init() once at startup",
                "Call `loop.init()` once when the agent starts."),
        Finding("run" in calls and "agent_eval_loop" in mods, "wraps each request in loop.run(...)",
                "Wrap each request: `with loop.run(name, intent=question, capability=...) as run:`."),
        Finding("deliver" in calls, "delivers the final answer (run.deliver)",
                "Call `run.deliver(answer)`: the delivered answer is what gets scored."),
        Finding(tools > 0, f"tools recorded with @loop.tool() ({tools} of {functions} functions)",
                "Decorate each tool function with `@loop.tool()` so tool checks can see the calls."),
    ]
    if "openai" in mods:
        out.append(Finding(True, "uses openai: chat.completions calls are recorded automatically"))
    if "anthropic" in mods:
        otel = importlib.util.find_spec("opentelemetry.sdk") is not None
        out.append(Finding(otel, "uses anthropic: recorded through OpenTelemetry",
                           "Install opentelemetry-sdk in the agent's environment, and set "
                           "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content to keep prompts and answers."))
    if not ({"openai", "anthropic"} & mods):
        out.append(Finding("span" in calls, "LLM calls recorded with loop.span(..., kind='llm')",
                           "No openai/anthropic import found: wrap each model call in "
                           "`with loop.span('llm.call', 'llm', model=...) as s:` and call "
                           "`s.set_output(...)`, `s.set_usage(tokens_in, tokens_out)`."))
    return out


def format_findings(path: str, findings: list[Finding]) -> str:
    lines = [f"Tracing check for {path}"]
    for f in findings:
        lines.append(f"  [{'ok' if f.ok else 'missing'}] {f.item}")
        if not f.ok and f.fix:
            lines.append(f"      fix: {f.fix}")
    missing = sum(not f.ok for f in findings)
    lines.append("")
    lines.append("Fully traced." if not missing else
                 f"{missing} gap(s). This check only reads the source; it never edits it. Minimal shape:\n\n"
                 + SNIPPET)
    return "\n".join(lines)
