# agent-eval-loop

> Working name. Phase 1 of 7: tracing works; scoring comes next. Full plan in [PLAN.md](PLAN.md).

A loop to improve LLM agents **on your own machine**: collect traces → score → build datasets → run the suite → change the prompt → compare.

Sibling of [`agent-eval-planner`](https://github.com/saulofilho/agent-eval-planner-python), which builds the evaluation suite from the agent contract but does not run it. This tool does the running.

## Also local

Everything lives in a `.agent-eval-loop/` folder inside your project: a `config.json` and a SQLite database. No account, no external service. The whole folder stays out of git, because traces can hold personal data.

## Install (development)

```bash
uv sync
uv run agent-eval-loop --version
```

The core needs nothing outside the Python standard library. `opentelemetry-sdk` is only needed to record Anthropic SDK calls.

## Quick start

```bash
agent-eval-loop init                    # creates .agent-eval-loop/ in the current folder
python examples/support_agent.py        # example agent: 2 tools, fake LLM, no API key
agent-eval-loop traces ls               # most recent runs
agent-eval-loop traces show <id>        # one run as a tree (the first characters of the id are enough)
agent-eval-loop traces show <id> --full # with full input and output
```

```
run 52e7bc48-…
  name:     support
  status:   ok   source: sdk   duration: 2ms
  intent:   How do I change my password?
  delivered: To change your password, go to Account → Security → Change password.
  spans:    3

  ├─ llm    fake_llm.chat  (fake-local-1)  10→14 tok  0ms
  ├─ tool   search_kb  0ms
  └─ llm    fake_llm.chat  (fake-local-1)  …
```

## Tracing your agent

```python
import agent_eval_loop as loop

loop.init()   # finds .agent-eval-loop/ from the current folder (or AGENT_EVAL_LOOP_DIR)

@loop.tool()
def search(query: str) -> list[dict]:
    ...

def handle(question: str) -> str:
    with loop.run("support", intent=question, capability="answer-customer") as run:
        answer = agent(question)
        run.deliver(answer)   # the final output, the one that gets scored
        return answer
```

- `loop.run(...)` — one agent run. If an exception escapes, the run is stored with status `error` and the exception is raised again.
- `@loop.tool()` — records each call: bound arguments, result, error. Works on async functions.
- `loop.span(name, kind="llm", model=...)` — any other step. Use `set_input`, `set_output`, `set_usage(tokens_in, tokens_out)` for a local or custom LLM. Outside `run()`, a span creates its own implicit run.
- No project found → `init()` returns `False` with one warning, and everything else becomes a no-op. A failed database write only logs a warning. **The SDK never breaks the agent.**

### LLM SDKs

`init()` instruments what is installed (`providers="auto"`; pass `providers=None` to turn it off):

| SDK | How |
|---|---|
| `openai` | `chat.completions.create` (sync and async) is wrapped in an `llm` span with messages, tools, answer and token usage. With `stream=True` only the input is stored. |
| `anthropic` | The SDK emits OpenTelemetry spans itself. With `opentelemetry-sdk` installed, `init()` adds a span processor that stores them, nested under the current `run()`. Prompts and answers are only included with `ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content`. |

### Agents in other languages (OpenTelemetry)

```bash
agent-eval-loop serve   # http://127.0.0.1:4318/v1/traces
```

Point any OpenTelemetry exporter at it with `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json` (protobuf is refused with a 415 that says so). Each trace becomes a run. Spans with `gen_ai.*` model or usage attributes become `llm` spans, `execute_tool` / `gen_ai.tool.name` spans become `tool` spans, the rest are `step` spans. Resent spans are not duplicated. It listens on loopback only unless you pass `--host`; there is no authentication.

## Redaction

On by default, in the SDK and in the receiver, before anything is written:

| Found | Stored as |
|---|---|
| email address | `[EMAIL]` |
| CPF / CNPJ (Brazilian tax IDs, check digits validated) | `[CPF]` / `[CNPJ]` |
| card number (Luhn validated) | `[CARD]` |
| API keys and tokens (`sk-…`, `AKIA…`, `ghp_…`, `xox…`, `Bearer …`, JWT) | `[SECRET]` |
| value of a field named `password`, `secret`, `token`, `api_key`, `authorization`, `cookie`… | `[SECRET]` |

Turn it off with `loop.init(redact=False)` or `agent-eval-loop serve --no-redact`.

## What the database holds

| Table | What it is |
|---|---|
| `projects` | the project |
| `runs` | one agent run, from request to delivered answer (`source`: `sdk` or `otlp`) |
| `spans` | steps inside a run: LLM call, tool or generic step |
| `scores` | scores per scorer (deterministic check, judge, human) |
| `datasets`, `dataset_cases` | datasets versioned by content hash |
| `experiments` | a prompt/model variant run N times on a dataset |

The schema version lives in `PRAGMA user_version`. Migrations are in `src/agent_eval_loop/schema/`. A database newer than the installation is refused.

## Tests

```bash
uv run pytest
```

## Licence

MIT.
