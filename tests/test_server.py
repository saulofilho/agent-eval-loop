import gzip
import json
import threading
import urllib.error
import urllib.request

import pytest

from agent_eval_loop.recorder import Recorder
from agent_eval_loop.server import is_loopback, make_server

from conftest import rows
from test_otel import otlp_span, payload


@pytest.fixture
def server(project):
    rec = Recorder(project)
    srv = make_server(rec, "127.0.0.1", 0)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    rec.close()


def post(url, body: bytes, headers: dict):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_accepts_json(server, project):
    body = json.dumps(payload(otlp_span("01", "root"))).encode()
    status, reply = post(server + "/v1/traces", body, {"Content-Type": "application/json"})
    assert (status, reply) == (200, {})
    assert rows(project, "SELECT name FROM runs") == [{"name": "root"}]


def test_accepts_gzip_and_reports_partial_success(server, project):
    body = gzip.compress(json.dumps(payload(otlp_span("01", "a"), {"name": "broken"})).encode())
    status, reply = post(server + "/v1/traces", body,
                         {"Content-Type": "application/json", "Content-Encoding": "gzip"})
    assert status == 200 and reply["partialSuccess"]["rejectedSpans"] == "1"
    assert len(rows(project, "SELECT id FROM spans")) == 1


def test_refuses_protobuf_with_a_hint(server):
    status, reply = post(server + "/v1/traces", b"\x0a\x00", {"Content-Type": "application/x-protobuf"})
    assert status == 415 and "http/json" in reply["message"]


def test_bad_json_and_wrong_path(server):
    assert post(server + "/v1/traces", b"{nope", {"Content-Type": "application/json"})[0] == 400
    assert post(server + "/v1/traces", b"[]", {"Content-Type": "application/json"})[0] == 400
    assert post(server + "/v1/metrics", b"{}", {"Content-Type": "application/json"})[0] == 404


def test_gzip_bomb_is_refused(server, monkeypatch):
    from agent_eval_loop import server as server_module

    monkeypatch.setattr(server_module, "MAX_BODY", 1024)
    body = gzip.compress(b" " * 10_000)
    status, _ = post(server + "/v1/traces", body,
                     {"Content-Type": "application/json", "Content-Encoding": "gzip"})
    assert status == 413


def test_is_loopback():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("localhost")
    assert not is_loopback("0.0.0.0") and not is_loopback("192.168.0.2")
