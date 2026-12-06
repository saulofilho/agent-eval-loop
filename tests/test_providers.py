import asyncio
import sys
import types

import pytest

import agent_eval_loop as loop
from agent_eval_loop import providers

from conftest import loads, rows


# --- OpenAI -------------------------------------------------------------------
# A stand-in for openai.resources.chat.completions (real path checked against
# openai 3.65: Completions.create / AsyncCompletions.create).

class Usage:
    prompt_tokens = 11
    completion_tokens = 7


class Message:
    def model_dump(self, mode="json"):
        return {"role": "assistant", "content": "hi there"}


class Choice:
    message = Message()


class Response:
    model = "gpt-test-2026"
    choices = [Choice()]
    usage = Usage()


@pytest.fixture
def fake_openai(monkeypatch):
    class Completions:
        def create(self, **kwargs):
            if kwargs.get("model") == "explode":
                raise RuntimeError("rate limited")
            return "STREAM" if kwargs.get("stream") else Response()

    class AsyncCompletions:
        async def create(self, **kwargs):
            return Response()

    module = types.ModuleType("openai.resources.chat.completions")
    module.Completions, module.AsyncCompletions = Completions, AsyncCompletions
    for name in ("openai", "openai.resources", "openai.resources.chat"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "openai.resources.chat.completions", module)
    return module


def test_openai_sync_async_stream_and_error(traced, fake_openai):
    assert providers.instrument_openai()
    assert providers.instrument_openai()  # second call does not wrap twice
    client, aclient = fake_openai.Completions(), fake_openai.AsyncCompletions()
    messages = [{"role": "user", "content": "hello, I am a@b.com"}]

    with loop.run("chat"):
        assert isinstance(client.create(model="gpt-test", messages=messages,
                                        extra_headers={"x": "1"}, max_tokens=50), Response)
        asyncio.run(aclient.create(model="gpt-test", messages=messages))
        assert client.create(model="gpt-test", messages=messages, stream=True) == "STREAM"
        with pytest.raises(RuntimeError):
            client.create(model="explode", messages=messages)

    spans = rows(traced, "SELECT * FROM spans ORDER BY started_at, rowid")
    assert [s["kind"] for s in spans] == ["llm"] * 4
    first = spans[0]
    assert first["model"] == "gpt-test-2026"
    assert (first["tokens_in"], first["tokens_out"]) == (11, 7)
    assert loads(first["input"]) == {"model": "gpt-test", "max_tokens": 50,
                                     "messages": [{"role": "user", "content": "hello, I am [EMAIL]"}]}
    assert loads(first["output"]) == [{"role": "assistant", "content": "hi there"}]
    assert spans[1]["tokens_in"] == 11
    assert loads(spans[2]["output"]) == {"not_captured": "streamed response"}
    assert spans[3]["error"] == "RuntimeError: rate limited"


def test_instrument_auto_skips_missing_packages(monkeypatch):
    monkeypatch.setattr(providers, "_installed", lambda name: False)
    assert providers.instrument("auto") == []
    assert providers.instrument(["nope"]) == []


# --- Anthropic (OpenTelemetry spans) -------------------------------------------

otel_sdk = pytest.importorskip("opentelemetry.sdk.trace")


@pytest.fixture
def anthropic_tracer():
    from opentelemetry.sdk.trace import TracerProvider

    provider = TracerProvider()
    provider.add_span_processor(providers.make_processor())
    yield provider.get_tracer("com.anthropic.sdk.python"), provider.get_tracer("my.app")
    provider.shutdown()


def fake_messages_create(tracer, *, error=False):
    from opentelemetry.trace import Status, StatusCode

    with tracer.start_as_current_span("anthropic.messages.create") as s:
        s.set_attribute("gen_ai.request.model", "claude-opus-5-5")
        s.set_attribute("gen_ai.usage.input_tokens", 120)
        s.set_attribute("gen_ai.usage.output_tokens", 30)
        s.set_attribute("gen_ai.output.messages", '[{"role": "assistant", "parts": []}]')
        if error:
            s.set_status(Status(StatusCode.ERROR, "overloaded"))


def test_anthropic_spans_join_the_current_run(traced, anthropic_tracer):
    sdk, app = anthropic_tracer
    with loop.run("agent") as r:
        with loop.span("plan") as plan:
            fake_messages_create(sdk)
        with app.start_as_current_span("not anthropic"):
            pass
        with sdk.start_as_current_span("anthropic.messages.tool_runner"):
            fake_messages_create(sdk)
            with sdk.start_as_current_span("anthropic.custom_tool_use get_weather"):
                pass

    spans = {s["name"]: s for s in rows(traced, "SELECT * FROM spans")}
    assert "not anthropic" not in spans
    assert {s["run_id"] for s in spans.values()} == {r.id}
    creates = [s for s in rows(traced, "SELECT * FROM spans WHERE name = 'anthropic.messages.create'"
                                       " ORDER BY started_at")]
    assert creates[0]["parent_id"] == plan.id
    assert (creates[0]["kind"], creates[0]["model"], creates[0]["tokens_in"]) == ("llm", "claude-opus-5-5", 120)
    assert loads(creates[0]["output"]) == [{"role": "assistant", "parts": []}]
    runner = spans["anthropic.messages.tool_runner"]
    assert creates[1]["parent_id"] == runner["id"]
    assert spans["get_weather"]["kind"] == "tool" and spans["get_weather"]["parent_id"] == runner["id"]


def test_anthropic_spans_outside_a_run_become_a_trace_run(traced, anthropic_tracer):
    sdk, _ = anthropic_tracer
    fake_messages_create(sdk, error=True)
    [run] = rows(traced, "SELECT * FROM runs")
    assert (run["source"], run["status"], run["name"]) == ("sdk", "error", "anthropic.messages.create")
    [span] = rows(traced, "SELECT * FROM spans")
    assert span["error"] == "overloaded" and span["run_id"] == run["id"]


def test_anthropic_processor_is_quiet_when_sdk_is_off(anthropic_tracer, project):
    sdk, _ = anthropic_tracer
    fake_messages_create(sdk)  # no init(): nothing stored, nothing raised
    assert rows(project, "SELECT * FROM spans") == []
