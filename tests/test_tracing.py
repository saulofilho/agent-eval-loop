import asyncio
import logging
import warnings

import pytest

import agent_eval_loop as loop
from agent_eval_loop import tracing

from conftest import loads, rows


def test_init_without_project_warns_and_is_noop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_EVAL_LOOP_DIR", raising=False)
    with pytest.warns(RuntimeWarning, match="is off"):
        assert loop.init(providers=None) is False
    assert not loop.enabled()

    @loop.tool()
    def add(a, b):
        return a + b

    with loop.run("x") as r:
        assert add(1, 2) == 3
        with loop.span("step") as s:
            s.set_output("fine")
        r.deliver("ok")


def test_init_from_env_and_subfolder(project, monkeypatch, tmp_path):
    inner = project.root / "src" / "agent"
    inner.mkdir(parents=True)
    monkeypatch.setenv("AGENT_EVAL_LOOP_DIR", str(inner))
    monkeypatch.chdir(tmp_path.parent)
    assert loop.init(providers=None)
    assert tracing.recorder().project.id == project.id


def test_run_with_tool_and_llm_span(traced):
    @loop.tool()
    def search(query: str, limit: int = 3) -> list:
        return [{"title": query}]

    with loop.run("support", intent="hi", conversation_id="c1", capability="answer",
                  metadata={"v": 1}) as r:
        with loop.span("chat", "llm", model="m1") as s:
            s.set_input([{"role": "user", "content": "hi"}])
            search("docs")
            s.set_output("hello")
            s.set_usage(10, 4)
        r.deliver({"text": "hello"})

    [run] = rows(traced, "SELECT * FROM runs")
    assert (run["name"], run["status"], run["source"]) == ("support", "ok", "sdk")
    assert (run["intent"], run["conversation_id"], run["capability"]) == ("hi", "c1", "answer")
    assert loads(run["output"]) == {"text": "hello"}
    assert loads(run["metadata"]) == {"v": 1}
    assert run["ended_at"] >= run["started_at"]

    spans = {s["name"]: s for s in rows(traced, "SELECT * FROM spans")}
    chat, tool = spans["chat"], spans["search"]
    assert (chat["kind"], chat["model"], chat["tokens_in"], chat["tokens_out"]) == ("llm", "m1", 10, 4)
    assert chat["parent_id"] is None
    assert tool["kind"] == "tool" and tool["parent_id"] == chat["id"]
    assert loads(tool["input"]) == {"query": "docs", "limit": 3}
    assert loads(tool["output"]) == [{"title": "docs"}]
    assert tool["run_id"] == chat["run_id"] == run["id"]


def test_exception_marks_run_and_span_as_error_and_is_reraised(traced):
    @loop.tool(name="boom")
    def explode():
        raise ValueError("bad input")

    with pytest.raises(ValueError):
        with loop.run("support"):
            explode()

    [run] = rows(traced, "SELECT * FROM runs")
    assert run["status"] == "error"
    assert loads(run["metadata"]) == {"error": "ValueError: bad input"}
    [span] = rows(traced, "SELECT * FROM spans")
    assert span["name"] == "boom" and span["error"] == "ValueError: bad input"


def test_async_tool(traced):
    @loop.tool
    async def fetch(url):
        await asyncio.sleep(0)
        return {"url": url}

    async def main():
        with loop.run("async"):
            return await asyncio.gather(fetch("a"), fetch("b"))

    assert asyncio.run(main()) == [{"url": "a"}, {"url": "b"}]
    spans = rows(traced, "SELECT * FROM spans ORDER BY name")
    assert [s["kind"] for s in spans] == ["tool", "tool"]
    assert len({s["run_id"] for s in spans}) == 1


def test_method_tool_drops_self(traced):
    class Agent:
        @loop.tool()
        def lookup(self, key):
            return key.upper()

    with loop.run("x"):
        assert Agent().lookup("k") == "K"
    [span] = rows(traced, "SELECT input FROM spans")
    assert loads(span["input"]) == {"key": "k"}


def test_span_outside_run_creates_implicit_run(traced):
    @loop.tool()
    def ping():
        return "pong"

    ping()
    with pytest.raises(RuntimeError):
        with loop.span("lonely"):
            raise RuntimeError("x")

    runs = {r["name"]: r for r in rows(traced, "SELECT * FROM runs")}
    assert runs["ping"]["status"] == "ok" and loads(runs["ping"]["output"]) == "pong"
    assert runs["lonely"]["status"] == "error"


def test_redaction_on_by_default(traced):
    with loop.run("x", intent="I am bob@example.com") as r:
        with loop.span("s", input={"card": "4111 1111 1111 1111", "password": "hunter2"}):
            pass
        r.deliver("token sk-abcdefghijklmnopqrstu")
    [run] = rows(traced, "SELECT intent, output FROM runs")
    assert run["intent"] == "I am [EMAIL]"
    assert loads(run["output"]) == "token [SECRET]"
    [span] = rows(traced, "SELECT input FROM spans")
    assert loads(span["input"]) == {"card": "[CARD]", "password": "[SECRET]"}


def test_redaction_can_be_turned_off(project):
    loop.init(project.root, redact=False, providers=None)
    with loop.run("x", intent="bob@example.com"):
        pass
    assert rows(project, "SELECT intent FROM runs")[0]["intent"] == "bob@example.com"


def test_unserializable_values_and_long_strings(traced):
    class Thing:
        def __repr__(self):
            return "<Thing>"

    with loop.span("s") as s:
        s.set_input({"obj": Thing(), "set": {1}, "raw": b"abc"})
        s.set_output("x" * 40_000)
    [span] = rows(traced, "SELECT input, output FROM spans")
    assert loads(span["input"]) == {"obj": "<Thing>", "set": [1], "raw": "<3 bytes>"}
    assert loads(span["output"]).endswith("[+8000 chars]")


def test_invalid_kind_is_a_programming_error(traced):
    with pytest.raises(ValueError, match="invalid kind"):
        with loop.span("s", "banana"):
            pass


def test_database_failure_never_breaks_the_agent(traced, caplog):
    tracing.recorder()._conn.close()   # every write fails from now on

    @loop.tool()
    def add(a, b):
        return a + b

    with caplog.at_level(logging.WARNING, logger="agent_eval_loop"):
        with loop.run("x") as r:
            assert add(2, 3) == 5
            r.deliver("still fine")
    assert "could not" in caplog.text


def test_shutdown_makes_sdk_noop_again(traced):
    loop.shutdown()
    with loop.run("after"):
        pass
    assert rows(traced, "SELECT * FROM runs") == []
