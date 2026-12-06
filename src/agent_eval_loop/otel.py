"""OpenTelemetry → database: converts OTel spans (OTLP JSON or OTel SDK objects).

Kind rules:
- 'llm': spans with gen_ai model/usage attributes, or Anthropic SDK calls;
- 'tool': gen_ai.operation.name == 'execute_tool', gen_ai.tool.name, or
  'anthropic.*tool_use <name>' spans;
- 'step': everything else.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from .recorder import Recorder, SpanRecord, ns_to_iso

log = logging.getLogger("agent_eval_loop")

LLM_NAMES = ("anthropic.messages.create", "anthropic.model_request", "anthropic.compaction")
TOOL_PREFIXES = ("anthropic.custom_tool_use ", "anthropic.tool_use ", "anthropic.mcp_tool_use ")
LLM_OPERATIONS = {"chat", "text_completion", "generate_content", "invoke_agent"}

# Attributes that become their own columns and leave 'attributes'.
CONTENT_KEYS = {
    "gen_ai.system_instructions", "gen_ai.input.messages", "gen_ai.output.messages",
    "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "anthropic.tool_result.content",
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "gen_ai.request.model", "gen_ai.response.model",
}


@dataclass
class OtelSpan:
    trace_id: str
    span_id: str
    name: str
    start_ns: int
    end_ns: int | None
    parent_id: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    error: str | None = None   # message when the status is ERROR ("" if none)


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def classify(o: OtelSpan) -> dict:
    """Returns the SpanRecord fields that depend on the span content."""
    a = o.attributes
    op = a.get("gen_ai.operation.name")
    tool_name = a.get("gen_ai.tool.name")
    prefix = next((p for p in TOOL_PREFIXES if o.name.startswith(p)), None)

    if op == "execute_tool" or tool_name or prefix:
        kind = "tool"
        name = tool_name or (o.name[len(prefix):] if prefix else o.name)
        input_ = _maybe_json(a.get("gen_ai.tool.call.arguments"))
        output = _maybe_json(a.get("gen_ai.tool.call.result", a.get("anthropic.tool_result.content")))
    elif (o.name in LLM_NAMES or op in LLM_OPERATIONS
          or "gen_ai.usage.input_tokens" in a or "gen_ai.request.model" in a):
        kind = "llm"
        name = o.name
        input_ = {k.split(".")[-1]: _maybe_json(a[k])
                  for k in ("gen_ai.system_instructions", "gen_ai.input.messages") if k in a} or None
        output = _maybe_json(a.get("gen_ai.output.messages"))
    else:
        kind, name, input_, output = "step", o.name, None, None

    rest = {k: v for k, v in a.items() if k not in CONTENT_KEYS}
    return {
        "kind": kind,
        "name": name,
        "model": a.get("gen_ai.response.model") or a.get("gen_ai.request.model"),
        "input": input_,
        "output": output,
        "tokens_in": _int(a.get("gen_ai.usage.input_tokens")),
        "tokens_out": _int(a.get("gen_ai.usage.output_tokens")),
        "attributes": rest or None,
    }


def to_record(o: OtelSpan, *, run_id: str, parent_id: str | None) -> SpanRecord:
    fields = classify(o)
    return SpanRecord(
        id=o.span_id, run_id=run_id, parent_id=parent_id,
        started_at=ns_to_iso(o.start_ns),
        ended_at=ns_to_iso(o.end_ns) if o.end_ns else None,
        error=(o.error or "error without message") if o.error is not None else None,
        **fields,
    )


def store_trace_span(rec: Recorder, o: OtelSpan, *, source: str = "otlp") -> bool:
    """Stores a span whose run is the trace itself (run id = trace id)."""
    rec.touch_otlp_run(
        id=o.trace_id, name=o.name, is_root=o.parent_id is None,
        started_at=ns_to_iso(o.start_ns),
        ended_at=ns_to_iso(o.end_ns) if o.end_ns else None,
        error=o.error is not None,
        conversation_id=o.attributes.get("gen_ai.conversation.id"),
        source=source,
    )
    return rec.add_span(to_record(o, run_id=o.trace_id, parent_id=o.parent_id))


# --- OTLP/HTTP JSON -----------------------------------------------------------


def _any_value(v: dict) -> Any:
    if not isinstance(v, dict):
        return v
    for key in ("stringValue", "boolValue", "doubleValue"):
        if key in v:
            return v[key]
    if "intValue" in v:
        return _int(v["intValue"])
    if "arrayValue" in v:
        return [_any_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return _attributes(v["kvlistValue"].get("values", []))
    if "bytesValue" in v:
        return f"<bytes {len(v['bytesValue'])}>"
    return None


def _attributes(items: list) -> dict[str, Any]:
    out = {}
    for item in items or []:
        if isinstance(item, dict) and "key" in item:
            out[item["key"]] = _any_value(item.get("value", {}))
    return out


def _is_error(status: dict | None) -> bool:
    code = (status or {}).get("code")
    return code in (2, "2", "STATUS_CODE_ERROR")


def parse_otlp_json(payload: dict) -> tuple[list[OtelSpan], int]:
    """Reads an ExportTraceServiceRequest in JSON. Returns (spans, rejected count)."""
    spans: list[OtelSpan] = []
    rejected = 0
    for rs in payload.get("resourceSpans") or []:
        resource = _attributes((rs.get("resource") or {}).get("attributes"))
        service = resource.get("service.name")
        for ss in rs.get("scopeSpans") or []:
            for raw in ss.get("spans") or []:
                try:
                    trace_id = str(raw["traceId"]).lower()
                    span_id = str(raw["spanId"]).lower()
                    name = str(raw["name"])
                    start = int(raw["startTimeUnixNano"])
                except (KeyError, TypeError, ValueError):
                    rejected += 1
                    continue
                if not trace_id or not span_id:
                    rejected += 1
                    continue
                attrs = _attributes(raw.get("attributes"))
                if service and "service.name" not in attrs:
                    attrs["service.name"] = service
                status = raw.get("status")
                spans.append(OtelSpan(
                    trace_id=trace_id, span_id=span_id, name=name, start_ns=start,
                    end_ns=_int(raw.get("endTimeUnixNano")),
                    parent_id=(str(raw.get("parentSpanId") or "").lower() or None),
                    attributes=attrs,
                    error=((status or {}).get("message") or "") if _is_error(status) else None,
                ))
    return spans, rejected


def ingest_otlp(rec: Recorder, payload: dict) -> tuple[int, int]:
    """Stores one OTLP request. Returns (accepted, rejected). Resends do not duplicate."""
    spans, rejected = parse_otlp_json(payload)
    accepted = 0
    for o in spans:
        try:
            store_trace_span(rec, o)
            accepted += 1
        except Exception as exc:  # noqa: BLE001 - one bad span must not drop the batch
            log.warning("agent-eval-loop: could not store span %s: %s", o.span_id, exc)
            rejected += 1
    return accepted, rejected
