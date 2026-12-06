# agent-eval-loop

> Working name. Phases 0–3 of 7 done: tracing, scoring and datasets work; running suites comes next. Full plan in [PLAN.md](PLAN.md).

A loop to improve LLM agents **on your own machine**: collect traces → score → build datasets → run the suite → change the prompt → compare.

Sibling of [`agent-eval-planner`](https://github.com/saulofilho/agent-eval-planner-python), which builds the evaluation suite from the agent contract but does not run it. This tool does the running.

## Also local

Everything lives in a `.agent-eval-loop/` folder inside your project: a `config.json` and a SQLite database. No account, no external service. The whole folder stays out of git, because traces can hold personal data.

## Install (development)

```bash
uv sync
uv run agent-eval-loop --version
```

The core needs nothing outside the Python standard library. Optional extras: `opentelemetry-sdk` to record Anthropic SDK calls, `agent-eval-loop[anthropic]` for a Claude judge, `agent-eval-loop[planner]` to read an agent contract with `agent-eval-planner`.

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

## Scoring

Two layers, in this order: free deterministic checks first, then an LLM judge with a rubric you fix in advance. Both live in `evals/` in your repository, next to the agent, so they are versioned with it.

```bash
agent-eval-loop checks init --capability answer-customer --tools search_kb,open_ticket
agent-eval-loop rubric init                  # writes evals/rubrics/rubric_v0.json
# edit the rubric: context, criteria, pass mark, and the judge model
agent-eval-loop rubric register rubric_v0    # frozen from now on
agent-eval-loop rubric calibrate rubric_v0   # 3 answers that must fail (3 paid calls)
python examples/support_agent.py             # new runs
agent-eval-loop score --judge rubric_v0      # checks on every run, judge on up to 20
agent-eval-loop review rubric_v0 --sample 10 # you score a blind sample
agent-eval-loop report                       # per capability, with judge × human agreement
```

### Checks (`evals/checks.json`)

| Check | Runs when | Fails when |
|---|---|---|
| `delivered` | always | the run errored or delivered nothing |
| `no_errors` | always | any step failed |
| `placeholders` | always | `{{ … }}` or `{% … %}` left in the answer |
| `pii_in_output` | on unless `"pii_in_output": false` | the answer echoed an email, CPF, CNPJ, card or key |
| `allowed_tools` / `forbidden_tools` / `expected_tools` | the key is set | a tool outside the list, a forbidden tool, or a missing expected tool |
| `max_tool_calls` | the key is set | more tool calls than allowed |
| `output_format` | `"output": {"type": "json", "required_fields": [...]}` | not JSON, not an object, or fields missing |
| `must_contain` / `must_not_contain` | the key is set (regular expressions) | a pattern is missing / present |
| `refusal` | `"never"` or `"always"` | the answer does / does not read like a refusal (heuristic, English and Portuguese) |
| `allowed_domains` | the key is set | the answer links to another domain |

`"*"` applies to every capability; a capability's own entry overrides it key by key. `checks init --contract agent.md` reads the contract with `agent-eval-planner`: the tools become `allowed_tools`, and its attack vectors are listed under `planner`, split into what checks cover (TOOL, PII) and what is left for the judge (SCOPE, INJECT, ROLE, EXFIL, HALLUC).

### The judge (`evals/rubrics/<id>.json`)

- **Pre-registered.** `rubric register` stores the rubric's hash and the time. A registered rubric never changes: edit it and the judge refuses to run, pointing you to `rubric_v1.json`. The judge only scores runs that started after registration; `--allow-earlier-runs` lets it score older ones, and those scores are marked post hoc.
- **You pick the judge.** The template leaves `judge.provider` and `judge.model` empty on purpose. `anthropic` uses the official SDK with structured outputs (credentials from `ant auth login` or `ANTHROPIC_API_KEY`); `openai-compatible` takes a `base_url`, such as a local Ollama at `http://localhost:11434/v1`, so judging can stay on your machine. Don't judge with the model under test. The judge model is part of the rubric, so changing it means a new version.
- **Blind.** The judge sees the request, the tool calls with results, and the answer. Never the run name, model, metadata or other scores. The run is marked as data, not instructions.
- **Pass mark declared up front:** `"pass": {"min_total": 8, "min_scores": {"grounded": 1}}`.
- **No silent fallback.** A refusal or a failed call is reported as a judge error, never as a score of 0, and no other model steps in.
- **Each judged run is a paid call** on a hosted model: `score` judges at most `--limit` runs (default 20) and prints the tokens used.

### People check the judge

`review` shows a random, reproducible (`--seed`) sample of judged runs without the judge's scores, and asks you to score each criterion. `report` then shows pass/fail agreement, Cohen's kappa, and per-criterion agreement. Under 10 reviews, it says the numbers are only a rough sign.

## Datasets

Scored runs become test cases in the `agent-eval-planner` `native` format, so the same suite can be run and checked by either tool.

```bash
agent-eval-loop dataset build support-v1 --from-traces --min-score 8
agent-eval-loop dataset build support-v1 --from-traces --contract agent.md   # + attack cases
agent-eval-loop dataset correct <run-id> "The answer it should have given."
agent-eval-loop dataset build fixes-v1 --from-traces --failures              # failed runs, corrected
agent-eval-loop dataset ls
agent-eval-loop dataset show support-v1
agent-eval-loop dataset export support-v1 -o suite.jsonl
```

- **One run, one case.** The request becomes the user message. `reference_answer` is the person's correction if there is one, else the answer of an approved run. `expected_tools` are the tools an approved run called; `forbidden_tools` come from `evals/checks.json`. Cases are in the `production-sample` suite, with the run id, its scores and why it was approved in `metadata`.
- **Approved** means a person passed it (`human:<rubric>`), or, with no human score, every check and the judge passed it. A person's score wins over the judge's.
- **Filters:** `--capability`, `--rubric`, `--min-score` (judge total), `--since` / `--until` (ISO dates), `--failures` or `--all-outcomes`, `--limit`. Failed runs need a correction in `evals/corrections.jsonl`; `--include-uncorrected` keeps them with a null reference, tagged `needs-reference`. Runs with `{{…}}` in them are left out, because the validator rejects the whole file.
- **Merged with attacks.** `--contract` reads the agent contract with `agent-eval-planner` and adds its adversarial cases (scope, injection, role, exfiltration, PII, tool misuse, hallucination) for the same capability and tools.
- **Validated before saving.** Every version goes through `agent-eval-planner`'s validator, with the tool lists from `evals/checks.json` (or the tools seen in runs). If it refuses, nothing is saved and the errors are printed.
- **Versioned by content hash, never overwritten.** Building the same cases again finds the existing version; anything different is a new version. `show` and `export` take `--version <hash prefix>`, latest by default.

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
| `scores` | one score per run and scorer: `check:<name>`, `judge:<rubric>`, `human:<rubric>` |
| `rubrics` | registered rubrics: content hash, body and registration time |
| `datasets`, `dataset_cases` | datasets versioned by content hash |
| `experiments` | a prompt/model variant run N times on a dataset |

The schema version lives in `PRAGMA user_version`. Migrations are in `src/agent_eval_loop/schema/`. A database newer than the installation is refused.

## Tests

```bash
uv run pytest
```

## Licence

MIT.
