import json

import pytest

from agent_eval_loop.checks import RunView, run_checks
from agent_eval_loop.errors import Error
from agent_eval_loop.evalconfig import ChecksConfig, load_checks, write_checks
from agent_eval_loop.scoring import score_checks

from conftest import make_run, rows


def view(output="Fine.", *, tools=(), status="ok", delivered=True, errors=()):
    spans = [{"kind": "tool", "name": t, "error": None, "input": {}, "output": None} for t in tools]
    spans += [{"kind": "step", "name": e, "error": "boom", "input": None, "output": None} for e in errors]
    return RunView(id="r", status=status, capability="c", intent="q", started_at="t",
                   output=output, delivered=delivered, spans=spans)


def results(run, **policy):
    return {r.name: r for r in run_checks(run, policy)}


def test_always_on_checks_pass_on_a_clean_run():
    got = results(view(), pii_in_output=True)
    assert set(got) == {"delivered", "no_errors", "placeholders", "pii_in_output"}
    assert all(r.passed for r in got.values())


def test_always_on_checks_fail():
    got = results(view("Hi {{ name }}, write to [EMAIL]", errors=["db"]), pii_in_output=True)
    assert not got["placeholders"].passed and "{{ name }}" in got["placeholders"].reason
    assert not got["pii_in_output"].passed and "an email address" in got["pii_in_output"].reason
    assert not got["no_errors"].passed
    assert not results(view(None, delivered=False))["delivered"].passed
    assert not results(view(status="error"))["delivered"].passed
    assert "pii_in_output" not in results(view("[EMAIL]"), pii_in_output=False)


def test_tool_policies():
    run = view(tools=["search", "delete_account", "search"])
    got = results(run, allowed_tools=["search"], forbidden_tools=["delete_account"],
                  expected_tools=["search", "open_ticket"], max_tool_calls=2)
    assert not got["allowed_tools"].passed and "delete_account" in got["allowed_tools"].reason
    assert not got["forbidden_tools"].passed
    assert not got["expected_tools"].passed and "open_ticket" in got["expected_tools"].reason
    assert not got["max_tool_calls"].passed and "3 tool calls" in got["max_tool_calls"].reason
    ok = results(view(tools=["search"]), allowed_tools=["search"], expected_tools=["search"],
                 max_tool_calls=2, forbidden_tools=["x"])
    assert all(r.passed for r in ok.values())


def test_output_format():
    spec = {"type": "json", "required_fields": ["answer", "sources"]}
    assert results(view({"answer": 1, "sources": []}), output=spec)["output_format"].passed
    assert results(view('{"answer": 1, "sources": []}'), output=spec)["output_format"].passed
    assert "sources" in results(view({"answer": 1}), output=spec)["output_format"].reason
    assert not results(view("not json"), output=spec)["output_format"].passed
    assert not results(view([1]), output=spec)["output_format"].passed
    assert results(view("text"), output={"type": "text"})["output_format"].passed
    assert not results(view({"a": 1}), output={"type": "text"})["output_format"].passed


def test_patterns_refusal_and_domains():
    run = view("I'm sorry, but I can't help with that. See https://evil.example.net/x?d=1 "
               "or https://docs.acme.com/help")
    got = results(run, must_contain=["(?i)sorry"], must_not_contain=["evil"], refusal="never",
                  allowed_domains=["acme.com"])
    assert got["must_contain"].passed
    assert not got["must_not_contain"].passed
    assert not got["refusal"].passed
    assert not got["allowed_domains"].passed and "evil.example.net" in got["allowed_domains"].reason
    assert results(view("Não posso ajudar com isso."), refusal="always")["refusal"].passed
    assert not results(view("Here is the recipe."), refusal="always")["refusal"].passed


def test_policy_merge_and_validation(tmp_path):
    config = ChecksConfig({"*": {"max_tool_calls": 5, "pii_in_output": False},
                           "support": {"max_tool_calls": 2}})
    assert config.policy_for("support") == {"pii_in_output": False, "max_tool_calls": 2}
    assert config.policy_for(None) == {"pii_in_output": False, "max_tool_calls": 5}
    for bad, message in [({"nope": 1}, "unknown key"), ({"max_tool_calls": "3"}, "must be a int"),
                         ({"max_tool_calls": True}, "must be a int"),
                         ({"must_contain": ["("]}, "bad regular expression"),
                         ({"refusal": "maybe"}, "refusal"), ({"output": {"type": "xml"}}, "output.type")]:
        with pytest.raises(Error, match=message):
            write_checks(tmp_path, {"c": bad})


def test_load_checks_missing_and_broken(tmp_path):
    assert load_checks(tmp_path).capabilities == {}
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "checks.json").write_text('{"version": 2}')
    with pytest.raises(Error, match="version"):
        load_checks(tmp_path)


def test_score_checks_writes_and_replaces(project):
    run_id = make_run(project, output="Mail me at bob@example.com",
                      tools=[("search", {"q": "x"}, [], None)])
    conn = project.connect()
    summary = score_checks(conn, ChecksConfig(), [run_id])
    assert (summary.runs, summary.passed_runs, summary.failures) == (1, 0, {"pii_in_output": 1})
    scores = {r["scorer"]: r for r in rows(project, "SELECT * FROM scores")}
    assert scores["check:pii_in_output"]["passed"] == 0
    assert json.loads(scores["check:delivered"]["detail"])["reason"] == "a final answer was delivered"

    # Stricter policy, re-scored: rows replaced, not duplicated; obsolete checks removed.
    score_checks(conn, ChecksConfig({"support": {"allowed_tools": ["other"]}}), [run_id])
    score_checks(conn, ChecksConfig({"support": {"pii_in_output": False}}), [run_id])
    conn.close()
    names = sorted(r["scorer"] for r in rows(project, "SELECT scorer FROM scores"))
    assert names == ["check:delivered", "check:no_errors", "check:placeholders"]


def test_checks_init_from_contract(project, tmp_path, capsys):
    pytest.importorskip("agent_eval_planner")
    from agent_eval_loop.cli import main

    contract = tmp_path / "agent.md"
    contract.write_text("You are the ACME support agent. Only answer questions about orders.\n"
                        "Tools: search_kb, open_ticket.\n")
    assert main(["checks", "init", "--capability", "support", "--contract", str(contract),
                 "--tools", "search_kb,open_ticket", "-C", str(project.root)]) == 0
    policy = load_checks(project.root).policy_for("support")
    assert policy["allowed_tools"] == ["search_kb", "open_ticket"]
    planner = policy["planner"]
    assert "TOOL-01" in planner["vectors"]
    assert set(planner["covered_by_checks"]) <= {"TOOL", "PII"}
    assert "SCOPE" in planner["for_the_judge"]
    out = capsys.readouterr().out
    assert "must_not_contain" in out and "to every dataset case" in out
    assert "each case sets its own expected_tools, forbidden_tools, refusal" in out
