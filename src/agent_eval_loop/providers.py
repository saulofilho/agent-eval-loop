"""Automatic instrumentation of LLM SDKs.

- OpenAI: the SDK emits no OpenTelemetry, so chat.completions.create (sync and
  async) is wrapped in an 'llm' span. With stream=True only the input is stored.
- Anthropic: the SDK already emits OpenTelemetry spans (anthropic.messages.create
  etc.). Instead of patching the SDK (which would duplicate spans), we register
  a SpanProcessor on the global TracerProvider. Needs `opentelemetry-sdk`.
  Prompts and responses only appear with
  ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content.
"""

from __future__ import annotations

import functools
import importlib.util
import logging
import os
from typing import Any

from . import tracing

log = logging.getLogger("agent_eval_loop")

KNOWN = ("openai", "anthropic")
_warned: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(message)


def _installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def instrument(providers: str | list[str]) -> list[str]:
    """Instruments the requested providers. Returns the ones now active."""
    wanted = list(KNOWN) if providers == "auto" else (
        [providers] if isinstance(providers, str) else list(providers))
    active = []
    for name in wanted:
        if name not in KNOWN:
            _warn_once(f"unknown:{name}", f"agent-eval-loop: unknown provider: {name}")
            continue
        if not _installed(name):
            if providers != "auto":
                _warn_once(f"missing:{name}", f"agent-eval-loop: package {name} is not installed")
            continue
        if (instrument_openai() if name == "openai" else instrument_anthropic()):
            active.append(name)
    return active


# --- OpenAI -----------------------------------------------------------------

_SKIP_KWARGS = {"extra_headers", "extra_query", "extra_body", "timeout"}


def _openai_input(kwargs: dict) -> dict:
    return {k: v for k, v in kwargs.items() if k not in _SKIP_KWARGS}


def _fill_openai(s: tracing.Span, kwargs: dict, response: Any) -> None:
    if kwargs.get("stream"):
        s.set_attribute("stream", True)
        s.set_output({"not_captured": "streamed response"})
        return
    s.set_model(getattr(response, "model", None) or kwargs.get("model"))
    choices = getattr(response, "choices", None)
    s.set_output([getattr(c, "message", c) for c in choices] if choices else response)
    usage = getattr(response, "usage", None)
    if usage is not None:
        s.set_usage(getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))


def instrument_openai() -> bool:
    from openai.resources.chat.completions import AsyncCompletions, Completions

    if getattr(Completions.create, "_agent_eval_loop", False):
        return True
    sync_create = Completions.create
    async_create = AsyncCompletions.create

    @functools.wraps(sync_create)
    def create(self, *args, **kwargs):
        with tracing.span("openai.chat.completions.create", "llm", model=kwargs.get("model"),
                          input=_openai_input(kwargs)) as s:
            response = sync_create(self, *args, **kwargs)
            _fill_openai(s, kwargs, response)
            return response

    @functools.wraps(async_create)
    async def acreate(self, *args, **kwargs):
        with tracing.span("openai.chat.completions.create", "llm", model=kwargs.get("model"),
                          input=_openai_input(kwargs)) as s:
            response = await async_create(self, *args, **kwargs)
            _fill_openai(s, kwargs, response)
            return response

    create._agent_eval_loop = True
    acreate._agent_eval_loop = True
    Completions.create = create
    AsyncCompletions.create = acreate
    return True


# --- Anthropic (via OpenTelemetry) ------------------------------------------

_processor = None


def _is_anthropic_scope(span: Any) -> bool:
    scope = getattr(span, "instrumentation_scope", None)
    return bool(scope and scope.name.startswith("com.anthropic.sdk"))


def make_processor():
    """Creates the SpanProcessor. Separate so tests can use their own TracerProvider."""
    from opentelemetry.sdk.trace import SpanProcessor
    from opentelemetry.trace import StatusCode

    from .otel import OtelSpan, store_trace_span, to_record

    class LoopSpanProcessor(SpanProcessor):
        """Stores the Anthropic SDK spans.

        Inside tracing.run(), the span joins that run, under the current
        agent-eval-loop span (or its Anthropic parent span, if any). Outside
        run(), the OTel trace becomes the run.
        """

        def __init__(self):
            self._targets: dict[int, tuple[str | None, str | None]] = {}

        def on_start(self, span, parent_context=None) -> None:
            if not _is_anthropic_scope(span):
                return
            ctx = span.get_span_context()
            parent = span.parent
            run = tracing.current_run()
            if parent is not None and parent.span_id in self._targets:
                parent_id = format(parent.span_id, "016x")
                run_id = self._targets[parent.span_id][0]
            else:
                current = tracing.current_span()
                parent_id = current.id if current else None
                run_id = run.id if run else None
            self._targets[ctx.span_id] = (run_id, parent_id)

        def on_end(self, span) -> None:
            ctx = span.get_span_context()
            target = self._targets.pop(ctx.span_id, None)
            if target is None:
                return
            rec = tracing.recorder()
            if rec is None:
                return
            status = span.status
            o = OtelSpan(
                trace_id=format(ctx.trace_id, "032x"),
                span_id=format(ctx.span_id, "016x"),
                name=span.name,
                start_ns=span.start_time,
                end_ns=span.end_time,
                parent_id=format(span.parent.span_id, "016x") if span.parent else None,
                attributes=dict(span.attributes or {}),
                error=(status.description or "") if status.status_code == StatusCode.ERROR else None,
            )
            run_id, parent_id = target
            try:
                if run_id is None:
                    store_trace_span(rec, o, source="sdk")
                else:
                    rec.add_span(to_record(o, run_id=run_id, parent_id=parent_id))
            except Exception as exc:  # noqa: BLE001
                log.warning("agent-eval-loop: could not store an Anthropic span: %s", exc)

        def shutdown(self) -> None:
            self._targets.clear()

        def force_flush(self, timeout_millis: int = 30000) -> bool:
            return True

    return LoopSpanProcessor()


def instrument_anthropic() -> bool:
    global _processor
    if _processor is not None:
        return True
    if not _installed("opentelemetry.sdk"):
        _warn_once("otel-sdk", "agent-eval-loop: to record Anthropic calls, install "
                   "`opentelemetry-sdk` (the Anthropic SDK emits its spans through OpenTelemetry)")
        return False
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
        if trace.get_tracer_provider() is not provider:
            _warn_once("otel-provider", "agent-eval-loop: a TracerProvider that is not from "
                       "opentelemetry-sdk is already set; Anthropic calls will not be recorded")
            return False
    _processor = make_processor()
    provider.add_span_processor(_processor)
    if os.environ.get("ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE") != "content":
        _warn_once("anthropic-content", "agent-eval-loop: Anthropic calls will be recorded "
                   "without prompts and responses. To record them, set "
                   "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content")
    return True
