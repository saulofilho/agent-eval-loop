import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_eval_loop import replay
from agent_eval_loop.cli import main

from conftest import default_verdict, rows


class FakeModels:
    """OpenAI-compatible: chat calls answer with the model name; judge calls get a verdict."""

    def __init__(self):
        self.chats: list[dict] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if "response_format" in body:
                    schema = body["response_format"]["json_schema"]["schema"]
                    content = json.dumps(default_verdict(body["messages"][1]["content"],
                                                         list(schema["properties"])))
                else:
                    owner.chats.append(body)
                    if body["model"] == "broken":
                        self.send_response(503)
                        self.end_headers()
                        return
                    content = "I don't know." if body["model"] == "lazy" else f"Answer from {body['model']}."
                reply = json.dumps({"model": body["model"], "choices": [
                    {"message": {"content": content}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def models():
    m = FakeModels()
    yield m
    m.server.shutdown()
    m.server.server_close()


def test_to_chat_formats():
    # custom span (the example agent): system + user + tool result
    system, msgs, approx = replay.to_chat([
        {"role": "system", "content": "Be brief."}, {"role": "user", "content": "hi", "email": "x"},
        {"role": "tool", "name": "search_kb", "content": [{"topic": "a", "text": "b"}]}])
    assert system == "Be brief." and approx
    assert msgs == [{"role": "user",
                     "content": 'hi\n\n[result of tool search_kb]: [{"topic": "a", "text": "b"}]'}]
    # OpenAI kwargs with a tool call
    system, msgs, approx = replay.to_chat({"model": "m", "messages": [
        {"role": "developer", "content": "Rules."}, {"role": "user", "content": "q"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "search", "arguments": "{}"}}]},
        {"role": "tool", "content": "found", "tool_call_id": "1"}]})
    assert system == "Rules." and approx and [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert "[tool calls: search({})]" in msgs[1]["content"]
    # OTel gen_ai attributes, text only
    system, msgs, approx = replay.to_chat({
        "instructions": [{"type": "text", "content": "Sys."}],
        "messages": [{"role": "user", "parts": [{"type": "text", "content": "hello"}]}]})
    assert (system, msgs, approx) == ("Sys.", [{"role": "user", "content": "hello"}], False)
    assert replay.to_chat("plain") == (None, [{"role": "user", "content": "plain"}], False)
    with pytest.raises(ValueError):
        replay.to_chat({"messages": []})


def test_cost():
    assert replay.cost({"input_per_mtok": 3, "output_per_mtok": 15}, 1000, 100) == pytest.approx(0.0045)
    assert replay.cost(None, 1, 1) is None


def example_runs(project, n=3):
    import runpy
    from pathlib import Path
    import agent_eval_loop as loop

    agent = runpy.run_path(str(Path(__file__).resolve().parent.parent / "examples" / "support_agent.py"))
    loop.init(project.root, providers=None)
    try:
        for q in ["How do I change my password?", "I need a copy of my invoice",
                  "When will my delivery arrive?"][:n]:
            agent["answer"](q, "ana@example.com")
    finally:
        loop.shutdown()


def write_models(project, url, **extra):
    path = replay.models_path(project.root)
    if not path.exists():
        replay.write_template(project.root)
    data = json.loads(path.read_text())
    data["models"] = {
        "small": {"provider": "openai-compatible", "base_url": url, "model": "small-1",
                  "price": {"input_per_mtok": 1, "output_per_mtok": 2}},
        "lazy": {"provider": "openai-compatible", "base_url": url, "model": "lazy", "price": None},
        **extra}
    data["prices"] = {"fake-local-1": {"input_per_mtok": 10, "output_per_mtok": 20}}
    path.write_text(json.dumps(data))


def test_select_final_calls(project):
    example_runs(project, 2)
    conn = project.connect()
    final = replay.select_calls(conn)
    every = replay.select_calls(conn, all_calls=True)
    assert len(final) == 2 and len(every) == 4
    assert replay.select_calls(conn, limit=1) and len(replay.select_calls(conn, limit=1)) == 1


def test_compare_models_cli(project, models, capsys):
    from agent_eval_loop.rubric import register
    from conftest import write_rubric

    root = str(project.root)
    assert main(["compare-models", "-C", root]) == 1
    assert "--init" in capsys.readouterr().err
    assert main(["compare-models", "--init", "-C", root]) == 0
    assert main(["compare-models", "-C", root]) == 1
    assert "Pick the model yourself" in capsys.readouterr().err
    write_models(project, models.url, broken={"provider": "openai-compatible", "base_url": models.url,
                                              "model": "broken"})
    conn = project.connect()
    register(conn, write_rubric(project, models.url))
    example_runs(project)
    assert main(["compare-models", "--judge", "rubric_v0", "-C", root]) == 0
    out = capsys.readouterr().out
    lines = {l.split()[0]: l for l in out.splitlines() if l.split() and l.split()[0] in
             ("original", "small", "lazy", "broken")}
    assert lines["small"].split()[-2] == "3/3"        # judge passes every replayed answer
    assert lines["lazy"].split()[-2] == "0/3"         # "I don't know." fails the judge
    assert "$0.0036" in lines["small"]                # 3 × (1000×1 + 100×2) / 1e6
    assert lines["lazy"].split()[-3] == "—"           # no price, no cost
    assert lines["broken"].split()[2] == "3"          # 3 errors, reported
    assert "approximate: 9" in out                    # final calls carry a tool result
    sent = models.chats[0]
    assert sent["messages"][0]["role"] == "system" and "support agent" in sent["messages"][0]["content"]
    assert rows(project, "SELECT COUNT(*) n FROM experiments")[0]["n"] == 3
    name = next(r["name"] for r in rows(project, "SELECT name FROM experiments") if "lazy" in r["name"])
    assert main(["experiment", "show", name, "-C", root]) == 0
    assert "the judge failed it" in capsys.readouterr().out
    assert main(["experiment", "compare", name, name, "-C", root]) == 1
    assert main(["compare-models", "--models", "nope", "-C", root]) == 1
