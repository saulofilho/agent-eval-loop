"""Tracing SDK: init(), run(), span() and @tool().

Main rule: the SDK never breaks the agent. With no project, everything is a
no-op, and any failure while writing only logs a warning.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import logging
import os
import uuid
import warnings
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from .errors import Error
from .project import find_project, now
from .recorder import Recorder, SpanRecord

log = logging.getLogger("agent_eval_loop")

ENV_DIR = "AGENT_EVAL_LOOP_DIR"

_recorder: Recorder | None = None
_current_run: contextvars.ContextVar["Run | None"] = contextvars.ContextVar(
    "agent_eval_loop_run", default=None
)
_current_span: contextvars.ContextVar["Span | None"] = contextvars.ContextVar(
    "agent_eval_loop_span", default=None
)


FAILED = object()


def _safe(action: str, fn: Callable, *args, **kwargs) -> Any:
    """Runs a database write. On failure: log a warning, return FAILED, carry on."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - tracing must never take the agent down
        log.warning("agent-eval-loop: could not %s: %s", action, exc)
        return FAILED


# --- init -------------------------------------------------------------------


def init(path: str | os.PathLike | None = None, *, redact: bool = True,
         providers: str | list[str] | None = "auto") -> bool:
    """Turns tracing on. Returns False (with one warning) if no project is found.

    path: the project folder or any folder inside it. Without path, uses the
    AGENT_EVAL_LOOP_DIR variable, then the current folder.
    providers: "auto" instruments the installed SDKs (openai, anthropic);
    None turns that off; a list picks which ones.
    """
    global _recorder
    start = path or os.environ.get(ENV_DIR) or Path.cwd()
    try:
        project = find_project(Path(start))
        if (_recorder is not None and _recorder.project.root == project.root
                and _recorder.redact_data == redact):
            return True  # already on for this project: calling init() twice is harmless
        shutdown()
        _recorder = Recorder(project, redact_data=redact)
    except Error as exc:
        warnings.warn(f"agent-eval-loop is off: {exc}", RuntimeWarning, stacklevel=2)
        return False
    except Exception as exc:  # locked database, permissions, etc.
        warnings.warn(f"agent-eval-loop is off: {exc}", RuntimeWarning, stacklevel=2)
        return False

    if providers:
        from . import providers as _providers

        _safe("instrument providers", _providers.instrument, providers)
    return True


def shutdown() -> None:
    """Closes the database. After this the SDK is a no-op again."""
    global _recorder
    if _recorder is not None:
        _safe("close the database", _recorder.close)
        _recorder = None


def enabled() -> bool:
    return _recorder is not None


def recorder() -> Recorder | None:
    return _recorder


def current_run() -> "Run | None":
    return _current_run.get()


def current_span() -> "Span | None":
    return _current_span.get()


# --- run --------------------------------------------------------------------


class Run:
    """One agent run. deliver() records the final answer, which is what gets scored."""

    def __init__(self, name: str, *, recorder: Recorder | None, implicit: bool = False):
        self.id = str(uuid.uuid4())
        self.name = name
        self.implicit = implicit
        self._recorder = recorder
        self._output: Any = None
        self._delivered = False
        self._metadata: dict = {}
        self._hosting = False  # set by the suite runner: the agent's own run() joins this one

    def deliver(self, output: Any) -> None:
        self._output = output
        self._delivered = True

    def set_metadata(self, **values: Any) -> None:
        self._metadata.update(values)


@contextmanager
def run(name: str, *, intent: str | None = None, conversation_id: str | None = None,
        capability: str | None = None, metadata: dict | None = None) -> Iterator[Run]:
    outer = _current_run.get()
    if outer is not None and outer._hosting:
        # Under the suite runner: the agent's run is the runner's run.
        if metadata:
            outer._metadata.update(metadata)
        yield outer
        return
    with _open_run(name, intent=intent, conversation_id=conversation_id,
                   capability=capability, metadata=metadata) as r:
        yield r


@contextmanager
def hosted_run(name: str, *, intent: str | None, capability: str | None,
               experiment_id: str, metadata: dict | None = None) -> Iterator[Run]:
    """A run opened by the suite runner. Any run() the agent opens inside joins it."""
    with _open_run(name, intent=intent, capability=capability, metadata=metadata,
                   experiment_id=experiment_id, hosting=True) as r:
        yield r


@contextmanager
def _open_run(name: str, *, intent: str | None, capability: str | None,
              conversation_id: str | None = None, metadata: dict | None = None,
              experiment_id: str | None = None, hosting: bool = False) -> Iterator[Run]:
    rec = _recorder
    r = Run(name, recorder=rec)
    r._hosting = hosting
    if metadata:
        r._metadata.update(metadata)
    if rec is not None:
        ok = _safe("open the run", rec.start_run, id=r.id, name=name, intent=intent,
                   conversation_id=conversation_id, capability=capability,
                   experiment_id=experiment_id)
        if ok is FAILED:
            rec = r._recorder = None
    run_token = _current_run.set(r)
    span_token = _current_span.set(None)
    status = "ok"
    try:
        yield r
    except BaseException as exc:
        status = "error"
        r._metadata["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _current_span.reset(span_token)
        _current_run.reset(run_token)
        if rec is not None:
            _safe("close the run", rec.finish_run, r.id, status=status,
                  output=r._output if r._delivered else None,
                  metadata=r._metadata or None)


# --- span -------------------------------------------------------------------


class Span:
    """One step inside a run. Use set_* to fill in what you learn along the way."""

    def __init__(self, name: str, kind: str, run: Run, parent: "Span | None"):
        if kind not in ("llm", "tool", "step"):
            raise ValueError(f"invalid kind: {kind!r} (use 'llm', 'tool' or 'step')")
        self.record = SpanRecord(
            id=str(uuid.uuid4()), run_id=run.id, kind=kind, name=name,
            started_at=now(), parent_id=parent.id if parent else None,
        )

    @property
    def id(self) -> str:
        return self.record.id

    def set_input(self, value: Any) -> None:
        self.record.input = value

    def set_output(self, value: Any) -> None:
        self.record.output = value

    def set_model(self, model: str | None) -> None:
        self.record.model = model

    def set_usage(self, tokens_in: int | None = None, tokens_out: int | None = None) -> None:
        self.record.tokens_in = tokens_in
        self.record.tokens_out = tokens_out

    def set_attribute(self, key: str, value: Any) -> None:
        if self.record.attributes is None:
            self.record.attributes = {}
        self.record.attributes[key] = value


@contextmanager
def span(name: str, kind: str = "step", *, model: str | None = None,
         input: Any = None) -> Iterator[Span]:
    """Opens a step. Outside run(), creates an implicit run named after the step."""
    rec = _recorder
    parent_run = _current_run.get()
    implicit: Run | None = None
    if parent_run is None:
        implicit = Run(name, recorder=rec, implicit=True)
        if rec is not None and _safe("open the implicit run", rec.start_run,
                                     id=implicit.id, name=name) is FAILED:
            rec = None
        parent_run = implicit
    s = Span(name, kind, parent_run, _current_span.get())
    s.record.model = model
    s.record.input = input
    token = _current_span.set(s)
    run_token = _current_run.set(parent_run) if implicit else None
    failed = False
    try:
        yield s
    except BaseException as exc:
        failed = True
        s.record.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _current_span.reset(token)
        if run_token is not None:
            _current_run.reset(run_token)
        s.record.ended_at = now()
        if rec is not None:
            _safe("store the span", rec.add_span, s.record)
            if implicit is not None:
                _safe("close the implicit run", rec.finish_run, implicit.id,
                      status="error" if failed else "ok",
                      output=s.record.output)


# --- @tool ------------------------------------------------------------------


def _bound_args(fn: Callable, args: tuple, kwargs: dict) -> dict:
    try:
        bound = inspect.signature(fn).bind(*args, **kwargs)
        bound.apply_defaults()
        values = dict(bound.arguments)
    except (TypeError, ValueError):
        values = {"args": list(args), "kwargs": kwargs}
    values.pop("self", None)
    values.pop("cls", None)
    return values


def tool(fn: Callable | None = None, *, name: str | None = None):
    """Records each call of the function as a 'tool' span: arguments, result and error.

    Works as @tool and @tool(name="search"), on plain and async functions.
    """

    def decorate(func: Callable) -> Callable:
        tool_name = name or func.__name__

        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                with span(tool_name, "tool", input=_bound_args(func, args, kwargs)) as s:
                    result = await func(*args, **kwargs)
                    s.set_output(result)
                    return result

            return async_wrapper

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with span(tool_name, "tool", input=_bound_args(func, args, kwargs)) as s:
                result = func(*args, **kwargs)
                s.set_output(result)
                return result

        return wrapper

    if fn is not None:
        return decorate(fn)
    return decorate
