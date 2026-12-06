import sqlite3

from agent_eval_loop import store
from agent_eval_loop.otel import OtelSpan, classify, ingest_otlp, parse_otlp_json
from agent_eval_loop.recorder import Recorder

from conftest import loads, rows

TRACE = "5B8EFFF798038103D269B633813FC60C"
T0 = 1_765_000_000_000_000_000


def attr(key, **value):
    return {"key": key, "value": value}


def otlp_span(span_id, name, parent=None, start=0, end=1_000_000, attributes=(), status=None):
    span = {
        "traceId": TRACE, "spanId": span_id, "name": name,
        "startTimeUnixNano": str(T0 + start), "endTimeUnixNano": str(T0 + end),
        "attributes": list(attributes),
    }
    if parent:
        span["parentSpanId"] = parent
    if status:
        span["status"] = status
    return span


def payload(*spans, service="py-agent"):
    return {"resourceSpans": [{
        "resource": {"attributes": [attr("service.name", stringValue=service)]},
        "scopeSpans": [{"scope": {"name": "app"}, "spans": list(spans)}],
    }]}


def test_attribute_value_types():
    [span], rejected = parse_otlp_json(payload(otlp_span("AA01", "x", attributes=[
        attr("s", stringValue="v"), attr("i", intValue="42"), attr("d", doubleValue=0.5),
        attr("b", boolValue=True), attr("arr", arrayValue={"values": [{"stringValue": "a"},
                                                                       {"intValue": "1"}]}),
        attr("kv", kvlistValue={"values": [attr("k", stringValue="v")]}),
        attr("raw", bytesValue="AAEC"),
    ])))
    assert rejected == 0
    assert span.trace_id == TRACE.lower() and span.span_id == "aa01"
    a = span.attributes
    assert (a["s"], a["i"], a["d"], a["b"]) == ("v", 42, 0.5, True)
    assert a["arr"] == ["a", 1] and a["kv"] == {"k": "v"} and a["raw"].startswith("<bytes")
    assert a["service.name"] == "py-agent"


def test_spans_missing_required_fields_are_rejected():
    bad = [{"name": "no ids"}, {"traceId": TRACE, "spanId": "01", "name": "no start"},
           {"traceId": "", "spanId": "01", "name": "x", "startTimeUnixNano": "1"}]
    spans, rejected = parse_otlp_json(payload(*bad, otlp_span("02", "ok")))
    assert [s.name for s in spans] == ["ok"] and rejected == 3


def test_classify_llm_tool_and_step():
    llm = classify(OtelSpan("t", "s", "chat gpt-x", 0, 1, attributes={
        "gen_ai.operation.name": "chat", "gen_ai.request.model": "gpt-x",
        "gen_ai.usage.input_tokens": 12, "gen_ai.usage.output_tokens": "3",
        "gen_ai.input.messages": '[{"role": "user", "parts": []}]',
        "gen_ai.output.messages": "not json", "other": 1}))
    assert (llm["kind"], llm["model"], llm["tokens_in"], llm["tokens_out"]) == ("llm", "gpt-x", 12, 3)
    assert llm["input"] == {"messages": [{"role": "user", "parts": []}]}
    assert llm["output"] == "not json"
    assert llm["attributes"] == {"gen_ai.operation.name": "chat", "other": 1}

    anthropic = classify(OtelSpan("t", "s", "anthropic.messages.create", 0, 1))
    assert anthropic["kind"] == "llm"

    tool = classify(OtelSpan("t", "s", "anthropic.custom_tool_use get_weather", 0, 1,
                             attributes={"gen_ai.tool.call.arguments": '{"city": "Recife"}'}))
    assert (tool["kind"], tool["name"], tool["input"]) == ("tool", "get_weather", {"city": "Recife"})
    semconv_tool = classify(OtelSpan("t", "s", "execute_tool search", 0, 1, attributes={
        "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "search"}))
    assert (semconv_tool["kind"], semconv_tool["name"]) == ("tool", "search")

    assert classify(OtelSpan("t", "s", "db.query", 0, 1))["kind"] == "step"


def test_ingest_child_before_parent_dedupe_and_errors(project):
    rec = Recorder(project)
    child = otlp_span("0002", "execute_tool search", parent="0001", start=100, end=200,
                      attributes=[attr("gen_ai.tool.name", stringValue="search")],
                      status={"code": 2, "message": "timeout"})
    root = otlp_span("0001", "handle_request", start=0, end=5_000_000,
                     attributes=[attr("gen_ai.conversation.id", stringValue="conv-9")])
    assert ingest_otlp(rec, payload(child)) == (1, 0)      # child first
    assert ingest_otlp(rec, payload(root, child)) == (2, 0)  # resend of child
    rec.close()

    [run] = rows(project, "SELECT * FROM runs")
    assert run["id"] == TRACE.lower() and run["source"] == "otlp"
    assert run["name"] == "handle_request"          # renamed when the root arrived
    assert run["status"] == "error" and run["conversation_id"] == "conv-9"
    assert run["started_at"] < run["ended_at"]

    spans = {s["id"]: s for s in rows(project, "SELECT * FROM spans")}
    assert set(spans) == {"0001", "0002"}           # no duplicate
    assert spans["0002"]["parent_id"] == "0001" and spans["0002"]["error"] == "timeout"
    assert spans["0002"]["kind"] == "tool"


def test_ingest_redacts_attribute_values(project):
    rec = Recorder(project)
    ingest_otlp(rec, payload(otlp_span("01", "chat", attributes=[
        attr("gen_ai.request.model", stringValue="m"),
        attr("gen_ai.input.messages", stringValue='[{"content": "I am x@y.com"}]'),
        attr("user.email", stringValue="x@y.com")])))
    rec.close()
    [span] = rows(project, "SELECT input, attributes FROM spans")
    assert loads(span["input"]) == {"messages": [{"content": "I am [EMAIL]"}]}
    assert loads(span["attributes"])["user.email"] == "[EMAIL]"


def test_migration_from_v1_keeps_data(tmp_path):
    path = tmp_path / "old.db"
    conn = store.connect(path)
    sql = dict(store._migrations())[1]
    conn.executescript(f"BEGIN; {sql} PRAGMA user_version = 1; COMMIT;")
    conn.execute("INSERT INTO projects VALUES ('p', 'p', 't')")
    conn.execute("INSERT INTO runs (id, project_id, name, started_at) VALUES ('r', 'p', 'n', 't')")
    conn.execute("INSERT INTO spans (id, run_id, kind, name, started_at) VALUES ('s', 'r', 'step', 'n', 't')")
    conn.commit()

    assert store.migrate(conn) == store.latest_version()
    assert conn.execute("SELECT source FROM runs").fetchone()[0] == "sdk"
    assert conn.execute("SELECT id FROM spans").fetchone()[0] == "s"
    # parent_id no longer needs the parent to exist
    conn.execute("INSERT INTO spans (id, run_id, parent_id, kind, name, started_at)"
                 " VALUES ('c', 'r', 'not-yet', 'step', 'n', 't')")
    # but run_id is still enforced, and spans still cascade with their run
    try:
        conn.execute("INSERT INTO spans (id, run_id, kind, name, started_at) VALUES ('x', 'nope', 'step', 'n', 't')")
        raise AssertionError("expected an IntegrityError")
    except sqlite3.IntegrityError:
        pass
    conn.execute("DELETE FROM runs")
    assert conn.execute("SELECT COUNT(*) FROM spans").fetchone()[0] == 0
