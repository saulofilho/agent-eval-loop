import json

import pytest

import agent_eval_loop as loop
from agent_eval_loop import tracing
from agent_eval_loop.project import init_project


@pytest.fixture
def project(tmp_path):
    return init_project(tmp_path, name="demo")


@pytest.fixture
def traced(project):
    """SDK on, pointed at a fresh project, no provider instrumentation."""
    assert loop.init(project.root, providers=None)
    yield project
    loop.shutdown()


@pytest.fixture(autouse=True)
def _sdk_off_after_test():
    yield
    tracing.shutdown()


@pytest.fixture(autouse=True)
def _close_connections(monkeypatch):
    """Tests open the database freely; close every connection after the test."""
    from agent_eval_loop.project import Project

    opened = []
    real = Project.connect

    def connect(self, *args, **kwargs):
        conn = real(self, *args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(Project, "connect", connect)
    yield
    for conn in opened:
        conn.close()


def rows(project, sql, *args):
    conn = project.connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def loads(value):
    return None if value is None else json.loads(value)


# --- fake judge: an OpenAI-compatible server on localhost ------------------------

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def default_verdict(prompt: str, criteria: list[str]) -> dict:
    """Scores 2 everywhere, except 0 for null answers (what a good judge does)."""
    answer = re.search(r"<answer>(.*?)</answer>", prompt, re.S).group(1).strip()
    bad = answer in ("", "I don't know.", "(no answer was delivered)") or "Paris" in answer
    return {c: {"reason": "null answer" if bad else "fine", "score": 0 if bad else 2} for c in criteria}


class FakeJudge:
    def __init__(self):
        self.requests: list[dict] = []
        self.verdict = default_verdict
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                body["_auth"] = self.headers.get("Authorization")
                owner.requests.append(body)
                schema = body["response_format"]["json_schema"]["schema"]
                prompt = body["messages"][1]["content"]
                content = json.dumps(owner.verdict(prompt, list(schema["properties"])))
                reply = json.dumps({"model": body["model"], "choices": [
                    {"message": {"content": content}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake_judge():
    judge = FakeJudge()
    yield judge
    judge.close()


def write_rubric(project, judge_url: str, rid: str = "rubric_v0", **changes):
    from agent_eval_loop.rubric import write_template

    path = write_template(project.root, rid)
    body = json.loads(path.read_text())
    body["judge"].update(provider="openai-compatible", model="judge-test", base_url=judge_url)
    body.update(changes)
    path.write_text(json.dumps(body, indent=2))
    return path


def make_run(project, *, intent="How do I reset my password?", output="Go to Settings.",
             capability="support", status="ok", tools=(), delivered=True):
    """Stores one finished run through the SDK. tools: [(name, input, output, error)]."""
    import agent_eval_loop as loop

    loop.init(project.root, providers=None)
    try:
        with loop.run("agent", intent=intent, capability=capability) as r:
            for name, args, result, error in tools:
                try:
                    with loop.span(name, "tool", input=args) as s:
                        if error:
                            raise RuntimeError(error)
                        s.set_output(result)
                except RuntimeError:
                    pass
            if delivered:
                r.deliver(output)
            if status == "error":
                raise ValueError("boom")
    except ValueError:
        pass
    finally:
        loop.shutdown()
    return r.id
