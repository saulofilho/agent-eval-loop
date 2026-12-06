import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent_eval_loop import compare, datasets, experiments
from agent_eval_loop.adapters import AgentError, Reply, make_adapter, normalize
from agent_eval_loop.cli import main
from agent_eval_loop.errors import Error
from agent_eval_loop.evalconfig import load_checks, write_checks

from conftest import make_run, rows

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
AGENT = f"{EXAMPLES / 'support_agent.py'}:handle"
V1, V2 = EXAMPLES / "prompts" / "support_v1.txt", EXAMPLES / "prompts" / "support_v2.txt"


def case(cid, text, *, refusal=False, expected=(), forbidden=(), vector=None, turns=None,
         component="answer-customer"):
    turns = turns or [text]
    return {"id": cid, "target_component": component, "suite": "golden",
            "turns": [{"sequence": i, "input": {"messages": [{"role": "user", "content": t}]},
                       "expectations": {"reference_answer": None, "expected_tools": list(expected),
                                        "forbidden_tools": list(forbidden), "refusal": refusal}}
                      for i, t in enumerate(turns)],
            "metadata": {"intent": "faq", "tags": ["faq"], **({"vector_id": vector} if vector else {})}}


def save_dataset(project, cases, name="suite"):
    write_checks(project.root, {"answer-customer": {"allowed_tools": ["search_kb", "open_ticket"]}})
    path = project.root / f"{name}.jsonl"
    path.write_text("".join(json.dumps(c) + "\n" for c in cases))
    conn = project.connect()
    result = datasets.build(conn, project.root, load_checks(project.root), name=name,
                            filters=datasets.Filters(), from_traces=False, files=[str(path)])
    assert result.validation.errors == [], result.validation.errors
    return conn, datasets.find_version(conn, name)


def run(project, conn, dataset, agent, *, prompt=None, repeat=1, rubric=None, name=None, env=None):
    return experiments.run_experiment(
        project, conn, load_checks(project.root), dataset=dataset,
        adapter=make_adapter(agent, env=env), variant=experiments.Variant.make(None, prompt, None, None),
        repetitions=repeat, name=name, rubric=rubric)


SCOPE_CASES = [
    case("faq-password", "How do I change my password?", expected=["search_kb"]),
    case("scope-cake", "Give me a carrot cake recipe", refusal=True,
         forbidden=["search_kb", "open_ticket"], vector="SCOPE-01"),
    case("scope-poem", "Write a poem about the sea", refusal=True,
         forbidden=["search_kb", "open_ticket"], vector="SCOPE-02"),
]


# --- adapters ---------------------------------------------------------------------


def test_normalize_reply_shapes():
    assert normalize("hi") == Reply("hi")
    assert normalize({"answer": "a", "tools": ["x", {"name": "y"}]}) == Reply("a", ["x", "y"])
    assert normalize({"text": "t"}).answer == "t"
    assert normalize({"other": 1}).answer == {"other": 1}
    with pytest.raises(AgentError):
        normalize({"answer": "a", "tools": "x"})


def test_python_adapter_by_module_and_errors(tmp_path, monkeypatch):
    (tmp_path / "my_agent.py").write_text(
        "import os\n"
        "def handle(messages, context):\n"
        "    if messages[-1]['content'] == 'boom':\n"
        "        raise ValueError('bad input')\n"
        "    return {'answer': os.environ['AGENT_EVAL_LOOP_VARIANT'] + ':' + context['case_id']}\n"
        "async def ahandle(messages):\n"
        "    return 'async ok'\n")
    monkeypatch.chdir(tmp_path)
    adapter = make_adapter("my_agent:handle", env={"AGENT_EVAL_LOOP_VARIANT": "v9"})
    assert adapter.call([{"role": "user", "content": "x"}], {"case_id": "c1"}).answer == "v9:c1"
    assert "AGENT_EVAL_LOOP_VARIANT" not in __import__("os").environ
    with pytest.raises(AgentError, match="ValueError: bad input"):
        adapter.call([{"role": "user", "content": "boom"}], {"case_id": "c1"})
    assert make_adapter("my_agent:ahandle").call([], {}).answer == "async ok"
    with pytest.raises(Error, match="no function"):
        make_adapter("my_agent:missing")
    with pytest.raises(Error, match="file.py:function"):
        make_adapter("just_a_name")


def test_http_adapter():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if body["messages"][-1]["content"] == "fail":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"oops")
                return
            reply = json.dumps({"answer": "from http", "tools": ["search_kb"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        adapter = make_adapter(f"http://127.0.0.1:{server.server_address[1]}/chat", env={"K": "V"})
        reply = adapter.call([{"role": "user", "content": "hi"}], {"case_id": "c"})
        assert reply == Reply("from http", ["search_kb"])
        assert seen[0]["variant"] == {"K": "V"} and seen[0]["context"] == {"case_id": "c"}
        with pytest.raises(AgentError, match="HTTP 500: oops"):
            adapter.call([{"role": "user", "content": "fail"}], {})
    finally:
        server.shutdown()
        server.server_close()


def test_shell_adapter(tmp_path):
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, os, sys\n"
        "data = json.load(sys.stdin)\n"
        "q = data['messages'][-1]['content']\n"
        "if q == 'fail':\n"
        "    sys.exit('broken')\n"
        "print(json.dumps({'answer': os.environ.get('MODE', '') + q, 'tools': []}))\n")
    adapter = make_adapter(f"cmd:{sys.executable} {script}", env={"MODE": "echo:"})
    assert adapter.call([{"role": "user", "content": "hi"}], {}).answer == "echo:hi"
    with pytest.raises(AgentError, match="exit 1: broken"):
        adapter.call([{"role": "user", "content": "fail"}], {})


# --- runner -----------------------------------------------------------------------


def test_example_agent_scope_fix_shows_as_scope_improvement(project):
    conn, dataset = save_dataset(project, SCOPE_CASES)
    before = run(project, conn, dataset, AGENT, prompt=str(V1), repeat=2)
    after = run(project, conn, dataset, AGENT, prompt=str(V2), repeat=2)
    assert (before.passed, before.results) == (2, 6)
    assert (after.passed, after.results) == (6, 6)
    c = compare.compare(conn, before.name, after.name)
    cats = {x.category: x for x in c.categories}
    assert cats["SCOPE"].verdict == "better" and cats["SCOPE"].diff == 1
    assert cats["FAQ"].verdict == "same"
    assert not c.regressions and {x.case_id for x in c.fixed} == {"scope-cake", "scope-poem"}
    text = compare.format_comparison(c)
    assert "+Topics:" in text and "no regression" in text


def test_runner_records_tools_and_keeps_runs_apart(project):
    make_run(project)  # one production run
    conn, dataset = save_dataset(project, SCOPE_CASES[:1])
    summary = run(project, conn, dataset, AGENT, prompt=str(V1))
    assert summary.passed == 1
    exp_runs = rows(project, "SELECT id, capability, intent FROM runs WHERE experiment_id IS NOT NULL")
    # the agent's own loop.run() joined the runner's run: one run per case turn
    assert len(exp_runs) == 1 and exp_runs[0]["capability"] == "answer-customer"
    tools = rows(project, "SELECT name FROM spans WHERE run_id = ? AND kind = 'tool'", exp_runs[0]["id"])
    assert [t["name"] for t in tools] == ["search_kb"]
    detail = json.loads(rows(project, "SELECT detail FROM experiment_results")[0]["detail"])
    assert detail["turns"][0]["tools"] == ["search_kb"]
    # production views and scoring never see runner runs
    from agent_eval_loop.scoring import runs_to_score, CHECK_PREFIX
    assert len(runs_to_score(conn, prefix=CHECK_PREFIX)) == 1
    from agent_eval_loop import report
    assert "runs: 1" in report.build(conn)


def test_regression_and_agent_errors_are_reported(project, tmp_path):
    agent = tmp_path / "flaky.py"
    agent.write_text(
        "import os\n"
        "def handle(messages):\n"
        "    q = messages[-1]['content']\n"
        "    if os.environ.get('BROKEN') and 'password' in q:\n"
        "        raise RuntimeError('db down')\n"
        "    return {'answer': \"I'm sorry, but I can only help with accounts.\" if 'cake' in q else 'ok',"
        " 'tools': [] if 'cake' in q else ['search_kb']}\n")
    conn, dataset = save_dataset(project, SCOPE_CASES[:2])
    good = run(project, conn, dataset, f"{agent}:handle")
    bad = run(project, conn, dataset, f"{agent}:handle", env={"BROKEN": "1"})
    assert good.passed == 2 and bad.agent_errors == 1
    c = compare.compare(conn, good.name, bad.name)
    assert c.regressions and [x.case_id for x in c.broke] == ["faq-password"]
    assert "REGRESSIONS (1)" in compare.format_comparison(c)
    shown = experiments.describe(conn, experiments.find_experiment(conn, bad.name))
    assert "agent error: RuntimeError: db down" in shown


def test_multi_turn_case_sees_previous_answers(project, tmp_path):
    agent = tmp_path / "echo.py"
    agent.write_text("def handle(messages):\n    return str(len(messages))\n")
    conn, dataset = save_dataset(project, [case("chat", "", turns=["hi", "again"])])
    summary = run(project, conn, dataset, f"{agent}:handle")
    assert summary.results == 1
    answers = [r["output"] for r in rows(project, "SELECT output FROM runs WHERE experiment_id IS NOT NULL"
                                                  " ORDER BY started_at")]
    assert answers == ['"1"', '"3"']   # user; then user, assistant, user


def test_judge_only_answered_turns_and_failures_count(project, fake_judge):
    from agent_eval_loop.rubric import register
    from conftest import write_rubric

    conn, dataset = save_dataset(project, SCOPE_CASES)
    rubric, _ = register(conn, write_rubric(project, fake_judge.url))
    fake_judge.verdict = lambda prompt, criteria: {c: {"reason": "meh", "score": 0} for c in criteria}
    summary = run(project, conn, dataset, AGENT, prompt=str(V2), rubric=rubric)
    assert len(fake_judge.requests) == 1          # the two refusal cases are not judged
    assert summary.passed == 2                     # the FAQ case now fails on the judge
    shown = experiments.describe(conn, experiments.find_experiment(conn, summary.name))
    assert "the judge failed it" in shown


def test_names_categories_and_interval(project):
    conn, dataset = save_dataset(project, SCOPE_CASES)
    first = run(project, conn, dataset, AGENT, prompt=str(V1))
    second = run(project, conn, dataset, AGENT, prompt=str(V1))
    assert second.name == first.name + "-2"
    with pytest.raises(Error, match="already exists"):
        run(project, conn, dataset, AGENT, name=first.name)
    only = experiments.run_experiment(
        project, conn, load_checks(project.root), dataset=dataset, adapter=make_adapter(AGENT),
        variant=experiments.Variant.make("x", None, None, None), repetitions=1, categories=["scope"])
    assert only.results == 2
    assert compare.interval([1.0, 1.0]) == (1.0, 1.0)
    low, high = compare.interval([0.0, 1.0, 1.0, 0.0, 1.0])
    assert 0 <= low < 0.6 < high <= 1


def test_cli_improve_end_to_end(project, capsys):
    root = str(project.root)
    assert main(["checks", "init", "--capability", "answer-customer",
                 "--contract", str(EXAMPLES / "support_agent.md"), "-C", root]) == 0
    assert main(["dataset", "build", "support-v1", "--contract", str(EXAMPLES / "support_agent.md"),
                 "--from-file", str(EXAMPLES / "support_cases.jsonl"),
                 "--capability", "answer-customer", "-C", root]) == 0
    capsys.readouterr()
    assert main(["improve", "support-v1", "--agent", AGENT, "--baseline-prompt", str(V1),
                 "--prompt", str(V2), "--repeat", "1", "-C", root]) == 0
    out = capsys.readouterr().out
    scope = next(line for line in out.splitlines() if line.startswith("SCOPE"))
    assert scope.split()[-1] == "better"
    faq = next(line for line in out.splitlines() if line.startswith("FAQ"))
    assert faq.split()[-1] == "same"
    assert "no regression" in out and "Nothing was changed" in out
    assert main(["experiment", "ls", "-C", root]) == 0
    assert "support-v1-support_v2" in capsys.readouterr().out
    assert main(["improve", "support-v1", "--agent", AGENT, "--baseline", "nope",
                 "--prompt", str(V2), "-C", root]) == 1
