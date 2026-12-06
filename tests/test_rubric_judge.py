import json
import sys
import types

import pytest

from agent_eval_loop import judge as judge_mod
from agent_eval_loop import rubric as rubric_mod
from agent_eval_loop.checks import load_run
from agent_eval_loop.errors import Error

from conftest import make_run, rows, write_rubric


def test_template_needs_a_judge_before_registering(project):
    path = rubric_mod.write_template(project.root)
    conn = project.connect()
    with pytest.raises(Error, match="Choose the judge"):
        rubric_mod.register(conn, path)
    with pytest.raises(Error, match="already exists"):
        rubric_mod.write_template(project.root)


@pytest.mark.parametrize("change, message", [
    ({"id": "Bad Id"}, "id must be"),
    ({"criteria": []}, "non-empty"),
    ({"pass": {"min_total": 99}}, "between 0 and 10"),
    ({"pass": {"min_total": 5, "min_scores": {"nope": 1}}}, "unknown criterion"),
    ({"capabilities": []}, "capabilities"),
])
def test_validation(project, change, message):
    body = json.loads(json.dumps(rubric_mod.TEMPLATE))
    body["judge"].update(provider="anthropic", model="claude-haiku-5-5")
    body.update(change)
    with pytest.raises(Error, match=message):
        rubric_mod.validate(body, "x")


def test_register_freezes_the_rubric(project):
    path = write_rubric(project, "http://127.0.0.1:1/v1")
    conn = project.connect()
    rubric, new = rubric_mod.register(conn, path)
    assert new and rubric.max_total == 10 and rubric.min_total == 8
    assert rubric_mod.register(conn, path)[1] is False        # same content: fine

    body = json.loads(path.read_text())
    body["pass"]["min_total"] = 6
    path.write_text(json.dumps(body))
    with pytest.raises(Error, match="rubric_v1.json"):
        rubric_mod.register(conn, path)
    with pytest.raises(Error, match="changed after it was registered"):
        rubric_mod.load_registered(conn, project.root, "rubric_v0")
    with pytest.raises(Error, match="is not registered"):
        rubric_mod.load_registered(conn, project.root, "rubric_v9")


def test_id_must_match_file_name(project):
    path = write_rubric(project, "http://x/v1")
    path.rename(path.with_name("other.json"))
    with pytest.raises(Error, match="must match the file name"):
        rubric_mod.read_file(path.with_name("other.json"))


def registered(project, fake_judge, **changes):
    conn = project.connect()
    rubric, _ = rubric_mod.register(conn, write_rubric(project, fake_judge.url, **changes))
    return conn, rubric


def test_prompt_is_blind_and_complete(project):
    run_id = make_run(project, intent="Reset password", output="Done",
                      tools=[("search", {"q": "reset"}, [{"t": "guide"}], None),
                             ("open_ticket", {"s": "x"}, None, "timeout")])
    conn = project.connect()
    conn.execute("UPDATE runs SET name = 'variant-B-secret', metadata = '{\"model\": \"gpt-x\"}'")
    rubric = rubric_mod.Rubric("r", json.loads(json.dumps(rubric_mod.TEMPLATE)), "t")
    prompt = judge_mod.build_prompt(rubric, load_run(conn, run_id))
    assert "<request>Reset password</request>" in prompt
    assert '<call n="1" tool="search">' in prompt and '[{"t": "guide"}]' in prompt
    assert "<error>RuntimeError: timeout</error>" in prompt
    assert "<answer>Done</answer>" in prompt
    assert '<criterion id="grounded">' in prompt and "0 = It invents" in prompt
    assert "variant-B" not in prompt and "gpt-x" not in prompt


def test_schema_and_parse(project):
    rubric = rubric_mod.Rubric("r", json.loads(json.dumps(rubric_mod.TEMPLATE)), "t")
    schema = judge_mod.verdict_schema(rubric)
    assert schema["required"] == [c["id"] for c in rubric.criteria]
    assert schema["properties"]["in_scope"]["properties"]["score"]["enum"] == [0, 2]
    good = {c["id"]: {"reason": "ok", "score": 2} for c in rubric.criteria}
    assert judge_mod.parse_verdict(rubric, good)["clear"]["score"] == 2
    for broken in [[], {**good, "clear": None}, {**good, "in_scope": {"score": 1}},
                   {**good, "clear": {"score": True}}]:
        with pytest.raises(judge_mod.JudgeError):
            judge_mod.parse_verdict(rubric, broken)


def test_judge_runs_registration_order_and_post_hoc(project, fake_judge):
    early = make_run(project, output="Go to Settings → Security.")
    conn, rubric = registered(project, fake_judge)
    late_ok = make_run(project, output="Go to Settings → Security.")
    late_bad = make_run(project, output="I don't know.")
    other_cap = make_run(project, capability="billing")

    ids, earlier = judge_mod.runs_to_judge(conn, rubric)
    assert set(ids) == {late_ok, late_bad, other_cap} and earlier == 1
    summary = judge_mod.judge_runs(conn, rubric, ids)
    assert (summary.judged, summary.passed, summary.errors) == (3, 2, [])
    assert summary.input_tokens == 300

    scores = {r["run_id"]: r for r in rows(project, "SELECT * FROM scores")}
    assert scores[late_bad]["value"] == 0 and scores[late_bad]["passed"] == 0
    detail = json.loads(scores[late_ok]["detail"])
    assert detail["model"] == "judge-test" and detail["post_hoc"] is False
    assert detail["criteria"]["grounded"] == {"score": 2, "reason": "fine"}

    assert judge_mod.runs_to_judge(conn, rubric) == ([], 1)   # already judged
    ids, _ = judge_mod.runs_to_judge(conn, rubric, allow_earlier=True)
    judge_mod.judge_runs(conn, rubric, ids)
    assert json.loads(rows(project, "SELECT detail FROM scores WHERE run_id = ?", early)[0]["detail"])["post_hoc"]


def test_rubric_capability_filter_and_api_key(project, fake_judge, monkeypatch):
    monkeypatch.setenv("JUDGE_KEY", "local-key")
    conn, rubric = registered(project, fake_judge, capabilities=["support"])
    body = rubric.body
    body["judge"]["api_key_env"] = "JUDGE_KEY"
    rubric = rubric_mod.Rubric(rubric.id, body, rubric.registered_at)
    support = make_run(project)
    make_run(project, capability="billing")
    ids, _ = judge_mod.runs_to_judge(conn, rubric)
    assert ids == [support]
    judge_mod.judge_runs(conn, rubric, ids)
    assert fake_judge.requests[-1]["_auth"] == "Bearer local-key"
    assert fake_judge.requests[-1]["response_format"]["json_schema"]["strict"] is True


def test_judge_errors_are_reported_not_scored(project, fake_judge):
    conn, rubric = registered(project, fake_judge)
    run_id = make_run(project)
    fake_judge.verdict = lambda prompt, criteria: {"clear": {"reason": "x", "score": 7}}
    summary = judge_mod.judge_runs(conn, rubric, [run_id])
    assert summary.judged == 0 and "did not score" in summary.errors[0][1]
    assert rows(project, "SELECT * FROM scores") == []

    dead = rubric_mod.Rubric(rubric.id, {**rubric.body, "judge": {**rubric.judge,
                             "base_url": "http://127.0.0.1:9/v1"}}, rubric.registered_at)
    assert "could not reach" in judge_mod.judge_runs(conn, dead, [run_id]).errors[0][1]


def test_calibrate(project, fake_judge):
    conn, rubric = registered(project, fake_judge)
    run = load_run(conn, make_run(project, tools=[("search", {"q": "a"}, [], None)]))
    results = judge_mod.calibrate(rubric, run)
    assert [passed for _, _, passed, _ in results] == [False, False, False]

    fake_judge.verdict = lambda prompt, criteria: {c: {"reason": "lenient", "score": 2} for c in criteria}
    assert all(passed for _, _, passed, _ in judge_mod.calibrate(rubric, run))


class FakeAnthropicModule(types.ModuleType):
    """Just enough of the anthropic SDK surface the judge touches."""

    def __init__(self, response=None, raise_exc=None):
        super().__init__("anthropic")
        for name in ("APIConnectionError", "APIStatusError"):
            setattr(self, name, type(name, (Exception,), {}))
        for name in ("AuthenticationError", "NotFoundError", "RateLimitError"):
            setattr(self, name, type(name, (self.APIStatusError,), {"message": "m", "status_code": 0}))
        module = self
        self.calls = []

        class Messages:
            def create(self, **kwargs):
                module.calls.append(kwargs)
                if raise_exc:
                    raise getattr(module, raise_exc)()
                return response

        class Anthropic:
            messages = Messages()

        self.Anthropic = Anthropic


def anthropic_response(text, stop_reason="end_turn"):
    block = types.SimpleNamespace(type="text", text=text)
    usage = types.SimpleNamespace(input_tokens=50, output_tokens=9)
    return types.SimpleNamespace(content=[block], stop_reason=stop_reason, usage=usage,
                                 model="claude-haiku-5-5")


def anthropic_rubric():
    body = json.loads(json.dumps(rubric_mod.TEMPLATE))
    body["judge"].update(provider="anthropic", model="claude-haiku-5-5", effort="low")
    return rubric_mod.Rubric("r", body, "t")


def test_anthropic_provider_request_shape(monkeypatch):
    rubric = anthropic_rubric()
    verdict = {c["id"]: {"reason": "ok", "score": 2} for c in rubric.criteria}
    fake = FakeAnthropicModule(anthropic_response(json.dumps(verdict)))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    scores, reply = judge_mod.ask(rubric, "prompt")
    call = fake.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["system"] == judge_mod.SYSTEM
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] == "low"
    assert "thinking" not in call and "fallbacks" not in call
    assert reply.usage == {"input_tokens": 50, "output_tokens": 9} and scores["clear"]["score"] == 2


@pytest.mark.parametrize("response, raise_exc, expected", [
    (anthropic_response("{}", "refusal"), None, "refused"),
    (anthropic_response("{}", "max_tokens"), None, "cut off"),
    (None, "RateLimitError", "rate limited"),
    (None, "APIConnectionError", "could not reach"),
])
def test_anthropic_provider_failures(monkeypatch, response, raise_exc, expected):
    monkeypatch.setitem(sys.modules, "anthropic", FakeAnthropicModule(response, raise_exc))
    with pytest.raises(judge_mod.JudgeError, match=expected):
        judge_mod.ask(anthropic_rubric(), "prompt")


def test_anthropic_missing_credentials_is_a_user_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", FakeAnthropicModule(None, "AuthenticationError"))
    with pytest.raises(Error, match="ant auth login"):
        judge_mod.ask(anthropic_rubric(), "prompt")
