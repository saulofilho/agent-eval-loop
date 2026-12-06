"""How the suite runner talks to a live agent.

Three kinds, picked from the --agent value:

    examples/support_agent.py:handle    a Python function (file path or module:function)
    my_pkg.agent:handle
    http://localhost:8000/chat          an HTTP endpoint (POST, JSON)
    cmd:node agent.js                   a shell command (JSON on stdin, answer on stdout)

Every agent gets the conversation as a list of {"role", "content"} messages.
It answers with a string, or with a JSON object:

    {"answer": "...", "tools": ["search_kb", ...]}

"tools" is only needed when the runner cannot see the tool calls itself: a
Python agent that uses @loop.tool() is recorded directly, so it can return a
plain string. The variant (prompt file, model, --set values) reaches the agent
as environment variables: AGENT_EVAL_LOOP_PROMPT, AGENT_EVAL_LOOP_MODEL,
AGENT_EVAL_LOOP_VARIANT and each --set KEY=VALUE. HTTP agents get the same
values in the body under "variant".
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .errors import Error

DEFAULT_TIMEOUT = 120.0


@dataclass
class Reply:
    answer: Any
    tools: list[str] | None = None   # reported by the agent; None when the runner records them


class AgentError(Exception):
    """The agent failed on one case. The runner records it and goes on."""


def normalize(value: Any) -> Reply:
    if isinstance(value, Reply):
        return value
    if isinstance(value, dict) and any(k in value for k in ("answer", "output", "text")):
        answer = next(value[k] for k in ("answer", "output", "text") if k in value)
        tools = value.get("tools")
        if tools is not None:
            if not isinstance(tools, list):
                raise AgentError('"tools" must be a list of names')
            tools = [t["name"] if isinstance(t, dict) else str(t) for t in tools]
        return Reply(answer, tools)
    return Reply(value)


@contextmanager
def _env(values: dict[str, str]) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Adapter:
    kind = "?"

    def __init__(self, spec: str, *, env: dict[str, str] | None = None,
                 timeout: float = DEFAULT_TIMEOUT):
        self.spec = spec
        self.env = dict(env or {})
        self.timeout = timeout

    def call(self, messages: list[dict], context: dict) -> Reply:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"kind": self.kind, "spec": self.spec}


class PythonAdapter(Adapter):
    """Calls fn(messages) or fn(messages, context) in this process."""

    kind = "python"

    def __init__(self, spec: str, **kw):
        super().__init__(spec, **kw)
        self.fn = load_function(spec)
        try:
            params = inspect.signature(self.fn).parameters
        except (TypeError, ValueError):
            params = {}
        self.wants_context = "context" in params

    def call(self, messages: list[dict], context: dict) -> Reply:
        args = (messages, context) if self.wants_context else (messages,)
        with _env(self.env):
            try:
                value = self.fn(*args)
                if inspect.isawaitable(value):
                    value = asyncio.run(value)
            except Exception as exc:
                raise AgentError(f"{type(exc).__name__}: {exc}") from exc
        return normalize(value)


def load_function(spec: str) -> Callable:
    target, sep, name = spec.rpartition(":")
    if not sep or not target or not name:
        raise Error(f"--agent {spec!r}: use path/to/file.py:function or package.module:function")
    if target.endswith(".py") or "/" in target or os.sep in target:
        path = Path(target).resolve()
        if not path.is_file():
            raise Error(f"--agent: no file {target}")
        module_name = f"_agent_eval_loop_agent_{abs(hash(str(path)))}"
        module_spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(module_spec)
        sys.path.insert(0, str(path.parent))
        try:
            module_spec.loader.exec_module(module)
        except Exception as exc:
            raise Error(f"--agent: importing {target} failed: {type(exc).__name__}: {exc}") from exc
        finally:
            sys.path.remove(str(path.parent))
    else:
        if str(Path.cwd()) not in sys.path:
            sys.path.insert(0, str(Path.cwd()))
        try:
            module = importlib.import_module(target)
        except Exception as exc:
            raise Error(f"--agent: importing {target} failed: {type(exc).__name__}: {exc}") from exc
    fn = getattr(module, name, None)
    if not callable(fn):
        raise Error(f"--agent: {target} has no function {name}")
    return fn


class HttpAdapter(Adapter):
    """POST {"messages", "context", "variant"}; reads a JSON or text answer."""

    kind = "http"

    def call(self, messages: list[dict], context: dict) -> Reply:
        body = json.dumps({"messages": messages, "context": context, "variant": self.env}).encode()
        request = urllib.request.Request(self.spec, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise AgentError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AgentError(f"could not reach {self.spec}: {exc}") from exc
        return normalize(_maybe_json(raw) if "json" in ctype or raw.lstrip()[:1] in "{[\"" else raw)


class ShellAdapter(Adapter):
    """Runs the command once per turn: JSON on stdin, answer on stdout."""

    kind = "shell"

    def __init__(self, spec: str, **kw):
        super().__init__(spec, **kw)
        self.argv = shlex.split(spec)
        if not self.argv:
            raise Error("--agent cmd: the command is empty")

    def call(self, messages: list[dict], context: dict) -> Reply:
        payload = json.dumps({"messages": messages, "context": context})
        try:
            done = subprocess.run(self.argv, input=payload, capture_output=True, text=True,
                                  timeout=self.timeout, env={**os.environ, **self.env})
        except subprocess.TimeoutExpired as exc:
            raise AgentError(f"timed out after {self.timeout:g}s") from exc
        except OSError as exc:
            raise AgentError(f"could not start {self.argv[0]}: {exc}") from exc
        if done.returncode != 0:
            raise AgentError(f"exit {done.returncode}: {done.stderr.strip()[-300:]}")
        out = done.stdout.strip()
        return normalize(_maybe_json(out))


def _maybe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def make_adapter(spec: str, *, env: dict[str, str] | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> Adapter:
    if spec.startswith(("http://", "https://")):
        return HttpAdapter(spec, env=env, timeout=timeout)
    if spec.startswith("cmd:"):
        return ShellAdapter(spec[4:].strip(), env=env, timeout=timeout)
    return PythonAdapter(spec, env=env, timeout=timeout)
