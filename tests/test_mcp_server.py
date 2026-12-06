"""The MCP server, driven over stdio like Claude Code or Cursor would."""

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = REPO / "examples"


def call_all(cwd: Path, steps: list[tuple[str, dict]]):
    """Starts the server in cwd, lists its tools, then calls each step; returns (tools, texts)."""
    async def go():
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "agent_eval_loop.mcp_server"], cwd=str(cwd))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                texts = []
                for name, args in steps:
                    result = await session.call_tool(name, args)
                    texts.append("\n".join(c.text for c in result.content if hasattr(c, "text")))
                return tools, texts
    return asyncio.run(go())


@pytest.fixture
def agent_repo(tmp_path):
    """A copy of the example agent in a fresh folder, as a user's repository would be."""
    for name in ("support_agent.py", "support_agent.md", "support_cases.jsonl"):
        shutil.copy(EXAMPLES / name, tmp_path / name)
    shutil.copytree(EXAMPLES / "prompts", tmp_path / "prompts")
    return tmp_path


def test_every_tool_declares_cost_and_safety(agent_repo):
    tools, _ = call_all(agent_repo, [])
    names = {t.name for t in tools}
    assert {"project_status", "tracing_check", "experiment_run", "failures", "report_html",
            "compare_models", "improve", "score_judge"} <= names
    for t in tools:
        assert t.meta["cost"] in ("free", "llm", "gpu"), t.name
        assert t.description.startswith(f"[cost: {t.meta['cost']}"), t.name
        assert t.annotations.read_only_hint is not None and t.annotations.destructive_hint is not None
        if t.annotations.read_only_hint:
            assert not t.annotations.destructive_hint, t.name
    by = {t.name: t for t in tools}
    paid = {n for n, t in by.items() if t.meta["cost"] == "llm"}
    assert paid == {"score_judge", "rubric_calibrate", "experiment_run", "improve", "compare_models"}
    assert by["checks_init"].meta["destructive"] and by["dataset_export"].meta["destructive"]


def test_where_it_fails_most_using_only_mcp_tools(agent_repo):
    """Done-when of Phase 6: from a bare agent folder to an answer and a report, only MCP tools."""
    steps = [
        ("project_status", {}),
        ("project_init", {"name": "support"}),
        ("tracing_check", {"agent_file": "support_agent.py"}),
        ("checks_init", {"capability": "answer-customer", "contract": "support_agent.md"}),
        ("dataset_build", {"name": "support-v1", "capability": "answer-customer",
                           "contract": "support_agent.md", "from_files": ["support_cases.jsonl"]}),
        ("experiment_run", {"dataset": "support-v1", "agent": "support_agent.py:handle",
                            "prompt": "prompts/support_v1.txt", "repeat": 1}),
        ("failures", {}),
        ("report_html", {}),
        ("improve", {"dataset": "support-v1", "agent": "support_agent.py:handle",
                     "prompt": "prompts/support_v2.txt", "baseline": "support-v1-support_v1",
                     "repeat": 1, "categories": ["SCOPE", "FAQ"]}),
    ]
    _, (status, init, tracing, checks, build, run, failures, report, improve) = call_all(agent_repo, steps)
    assert status.startswith("[failed") and "agent-eval-loop init" in status
    assert "Created project" in init
    assert "Fully traced." in tracing
    assert "allowed_tools" in checks
    assert "validated, saved" in build
    assert "support-v1-support_v1: 3/14 passed" in run
    assert "Where it fails most" in failures and "SCOPE: 2/2 failed (100%)" in failures
    assert "report.html" in report and (agent_repo / ".agent-eval-loop" / "report.html").is_file()
    scope = next(line for line in improve.splitlines() if line.startswith("SCOPE"))
    assert scope.split()[-1] == "better" and "no regression" in improve
    assert "Nothing was changed" in improve
    # the agent's prompt file is untouched
    assert (agent_repo / "prompts" / "support_v1.txt").read_text() == \
        (EXAMPLES / "prompts" / "support_v1.txt").read_text()


def test_errors_come_back_as_text(agent_repo):
    _, (missing, bad_improve) = call_all(agent_repo, [
        ("trace_show", {"run_id": "nope"}),
        ("improve", {"dataset": "x", "agent": "a.py:f", "prompt": "p.txt"}),
    ])
    assert missing.startswith("[failed")
    assert "exactly one of baseline" in bad_improve


def test_plugin_manifests_agree():
    plugin = json.loads((REPO / "plugin" / ".claude-plugin" / "plugin.json").read_text())
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())
    cursor = json.loads((REPO / ".cursor-plugin" / "plugin.json").read_text())
    from agent_eval_loop import __version__
    assert plugin["version"] == market["plugins"][0]["version"] == cursor["version"] == __version__
    assert json.loads((REPO / "plugin" / ".mcp.json").read_text()) == json.loads((REPO / "mcp.json").read_text())
    skills = sorted(p.parent.name for p in (REPO / "plugin" / "skills").glob("*/SKILL.md"))
    assert skills == ["building-dataset", "comparing-models", "ensuring-tracing", "improving-prompt",
                      "scoring-runs", "using-agent-eval-loop"]
    for name in skills:
        text = (REPO / "plugin" / "skills" / name / "SKILL.md").read_text()
        assert text.startswith(f"---\nname: {name}\ndescription:"), name
