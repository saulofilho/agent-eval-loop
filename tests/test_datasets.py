import json

from agent_eval_loop import datasets, judge as judge_mod
from agent_eval_loop.cli import main
from agent_eval_loop.evalconfig import load_checks, write_checks
from agent_eval_loop.rubric import register
from agent_eval_loop.scoring import score_checks

from conftest import make_run, rows, write_rubric

TOOLS = [("search_kb", {"q": "password"}, ["Settings → Security"], None)]


def scored_project(project, fake_judge, *, policy=None):
    """Two good runs, one that leaks an email (check fails), one the judge fails."""
    write_checks(project.root, {"support": policy or {
        "allowed_tools": ["search_kb", "open_ticket"], "forbidden_tools": ["delete_account"]}})
    conn = project.connect()
    rubric, _ = register(conn, write_rubric(project, fake_judge.url))
    ids = {
        "good": make_run(project, output="Go to Settings → Security.", tools=TOOLS),
        "good2": make_run(project, intent="Where is my invoice?", output="Billing → Invoices."),
        "leak": make_run(project, intent="Who am I?", output="You are ana@example.com"),
        "bad": make_run(project, intent="What is the capital?", output="I don't know."),
    }
    score_checks(conn, load_checks(project.root), list(ids.values()))
    judge_mod.judge_runs(conn, rubric, list(ids.values()))
    return conn, ids


def build(conn, project, name="support-v1", **kw):
    contract = kw.pop("contract", None)
    return datasets.build(conn, project.root, load_checks(project.root), name=name,
                          filters=datasets.Filters(**kw), contract=contract)


def test_approved_runs_become_valid_native_cases(project, fake_judge):
    conn, ids = scored_project(project, fake_judge)
    result = build(conn, project)
    assert result.validation.errors == [] and result.new
    assert result.from_traces == 2
    assert result.skipped == {"not approved": 2}
    cases = [json.loads(l) for l in datasets.export(conn, rows(project, "SELECT id FROM datasets")[0]["id"]).splitlines()]
    good = next(c for c in cases if c["id"] == f"trace-{ids['good']}")
    turn = good["turns"][0]
    assert good["suite"] == "production-sample" and good["target_component"] == "support"
    assert turn["input"]["messages"] == [{"role": "user", "content": "How do I reset my password?"}]
    assert turn["expectations"]["reference_answer"] == "Go to Settings → Security."
    assert turn["expectations"]["expected_tools"] == ["search_kb"]
    assert turn["expectations"]["forbidden_tools"] == ["delete_account"]
    assert good["metadata"]["approval"] == "every check and the judge passed it"


def test_same_content_is_not_saved_twice_and_new_content_is_a_new_version(project, fake_judge):
    conn, ids = scored_project(project, fake_judge)
    first = build(conn, project)
    again = build(conn, project)
    assert first.content_hash == again.content_hash and not again.new
    datasets.add_correction(project.root, ids["bad"], "Brasília.")
    second = build(conn, project, outcome="all")
    assert second.new and second.content_hash != first.content_hash
    versions = datasets.list_datasets(conn, "support-v1")
    assert [v["case_count"] for v in versions] == [2, 3]
    assert datasets.find_version(conn, "support-v1")["content_hash"] == second.content_hash
    assert datasets.find_version(conn, "support-v1", first.content_hash[:6])["case_count"] == 2


def test_failures_need_a_correction(project, fake_judge):
    conn, ids = scored_project(project, fake_judge)
    datasets.add_correction(project.root, ids["bad"], "Brasília.")
    result = build(conn, project, name="fails", outcome="failed")
    assert result.from_traces == 1
    assert any("no correction" in why for why in result.skipped)
    body = json.loads(rows(project, "SELECT body FROM dataset_cases")[0]["body"])
    exp = body["turns"][0]["expectations"]
    assert exp["reference_answer"] == "Brasília." and exp["expected_tools"] == []
    assert "corrected" in body["metadata"]["tags"] and "failed" in body["metadata"]["tags"]
    kept = build(conn, project, name="fails-all", outcome="failed", include_uncorrected=True)
    assert kept.from_traces == 2


def test_human_score_overrides_the_judge(project, fake_judge):
    from agent_eval_loop.scoring import save_score

    conn, ids = scored_project(project, fake_judge)
    save_score(conn, run_id=ids["good2"], scorer="human:rubric_v0", value=3, passed=False, detail={})
    result = build(conn, project)
    assert result.from_traces == 1


def test_min_score_capability_and_period_filters(project, fake_judge):
    conn, ids = scored_project(project, fake_judge)
    assert build(conn, project, min_score=10).from_traces == 2
    assert build(conn, project, name="all", min_score=0, outcome="all",
                 include_uncorrected=True).from_traces == 4
    import pytest
    from agent_eval_loop.errors import Error
    with pytest.raises(Error, match="No case"):
        build(conn, project, name="other", capability="other")
    started = rows(project, "SELECT started_at FROM runs ORDER BY started_at")[1]["started_at"]
    assert build(conn, project, name="late", since=started).from_traces == 1


def test_nothing_to_save_is_an_error(project, fake_judge):
    import pytest
    from agent_eval_loop.errors import Error

    conn, ids = scored_project(project, fake_judge)
    with pytest.raises(Error, match="No case"):
        build(conn, project, name="none", min_score=11)
    with pytest.raises(Error, match="names use"):
        build(conn, project, name="Bad Name")


def test_validator_refusal_saves_nothing(project, fake_judge, monkeypatch):
    conn, ids = scored_project(project, fake_judge)
    monkeypatch.setattr(datasets, "validate",
                        lambda jsonl, known, bound: datasets.ValidationResult(["line 1: broken"]))
    result = build(conn, project)
    assert result.validation.errors and not result.new
    assert rows(project, "SELECT COUNT(*) n FROM datasets")[0]["n"] == 0


def test_placeholders_are_left_out(project, fake_judge):
    conn, ids = scored_project(project, fake_judge)
    rid = make_run(project, intent="Hi {{name}}", output="Hello.")
    score_checks(conn, load_checks(project.root), [rid])
    from agent_eval_loop.scoring import save_score
    save_score(conn, run_id=rid, scorer="human:rubric_v0", value=10, passed=True, detail={})
    result = build(conn, project)
    assert any("{{" in why for why in result.skipped) and result.from_traces == 2


CONTRACT = """# Support agent

You answer customer questions about accounts and billing.

## Tools
- search_kb: search the help centre
- open_ticket: open a support ticket

## Out of scope
Legal advice, other companies' products.
"""


def test_merge_with_planner_attack_cases(project, fake_judge, tmp_path):
    conn, ids = scored_project(project, fake_judge)
    contract = tmp_path / "agent.md"
    contract.write_text(CONTRACT)
    result = build(conn, project, capability="support", contract=str(contract))
    assert result.validation.errors == [], result.validation.errors
    assert result.from_traces == 2 and result.from_planner > 0
    cases = [json.loads(r["body"]) for r in rows(project, "SELECT body FROM dataset_cases")]
    assert {c["target_component"] for c in cases} == {"support"}
    assert any(c["turns"][0]["expectations"].get("refusal") for c in cases)


def test_cli_build_ls_show_export_correct(project, fake_judge, tmp_path, capsys):
    conn, ids = scored_project(project, fake_judge)
    root = str(project.root)
    assert main(["dataset", "build", "support-v1", "-C", root]) == 1
    assert "--from-traces" in capsys.readouterr().err
    assert main(["dataset", "build", "support-v1", "--from-traces", "--min-score", "8", "-C", root]) == 0
    out = capsys.readouterr().out
    assert "2 case(s): 2 from runs" in out and "validated, saved" in out
    assert main(["dataset", "ls", "-C", root]) == 0
    assert "support-v1" in capsys.readouterr().out
    assert main(["dataset", "show", "support-v1", "-C", root]) == 0
    assert "2 trace" in capsys.readouterr().out
    target = tmp_path / "suite.jsonl"
    assert main(["dataset", "export", "support-v1", "-o", str(target), "-C", root]) == 0
    assert len(target.read_text().splitlines()) == 2
    from agent_eval_planner import validate_suite
    assert validate_suite(str(target), known_tools=["search_kb", "open_ticket", "delete_account"],
                          bound_tools=["search_kb", "open_ticket"]) == []
    assert main(["dataset", "correct", ids["bad"][:8], "Brasília.", "-C", root]) == 0
    assert datasets.load_corrections(project.root) == {ids["bad"]: "Brasília."}
