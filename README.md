# agent-eval-loop

**Site:** [saulofilho.github.io/agent-eval-loop](https://saulofilho.github.io/agent-eval-loop/) (source in [docs/](docs/))

> Working name. Phases 0–6 of 7 done: tracing, scoring, datasets, running suites against a live agent, a static HTML report, and a plugin (MCP + skills) for coding agents. Local fine-tuning comes last and is optional. Full plan in [PLAN.md](PLAN.md).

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
- **Hand-written cases:** `--from-file cases.jsonl` adds your own `native` cases (see [examples/support_cases.jsonl](examples/support_cases.jsonl)).
- **Filters:** `--capability`, `--rubric`, `--min-score` (judge total), `--since` / `--until` (ISO dates), `--failures` or `--all-outcomes`, `--limit`. Failed runs need a correction in `evals/corrections.jsonl`; `--include-uncorrected` keeps them with a null reference, tagged `needs-reference`. Runs with `{{…}}` in them are left out, because the validator rejects the whole file.
- **Merged with attacks.** `--contract` reads the agent contract with `agent-eval-planner` and adds its adversarial cases (scope, injection, role, exfiltration, PII, tool misuse, hallucination) for the same capability and tools.
- **Validated before saving.** Every version goes through `agent-eval-planner`'s validator, with the tool lists from `evals/checks.json` (or the tools seen in runs). If it refuses, nothing is saved and the errors are printed.
- **Versioned by content hash, never overwritten.** Building the same cases again finds the existing version; anything different is a new version. `show` and `export` take `--version <hash prefix>`, latest by default.

## Run and improve

An experiment runs every case of a dataset version against your live agent, several times, because answers vary.

```bash
agent-eval-loop experiment run support-v1 --agent examples/support_agent.py:handle --prompt prompts/v1.txt
agent-eval-loop experiment ls
agent-eval-loop experiment show support-v1-v1
agent-eval-loop experiment compare support-v1-v1 support-v1-v2
agent-eval-loop improve support-v1 --agent … --baseline support-v1-v1 --prompt prompts/v2.txt
```

### Connecting your agent (`--agent`)

| Value | What happens |
|---|---|
| `path/to/agent.py:handle` or `package.module:handle` | calls `handle(messages)` (or `handle(messages, context)`) in this process; async works |
| `http://localhost:8000/chat` | POSTs `{"messages", "context", "variant"}` as JSON |
| `cmd:node agent.js` | runs the command per turn, JSON on stdin, answer on stdout |

`messages` is the conversation as `{"role", "content"}` items. The agent answers with a string, or with `{"answer": "...", "tools": ["search_kb"]}`. `tools` is only needed when the runner can't see the calls itself: a Python agent that uses `@loop.tool()` is recorded directly, because its own `loop.run()` joins the runner's run.

The variant reaches the agent as environment variables: `--prompt` sets `AGENT_EVAL_LOOP_PROMPT` (the file path), `--model` sets `AGENT_EVAL_LOOP_MODEL`, `--set KEY=VALUE` sets anything else, and `AGENT_EVAL_LOOP_VARIANT` holds the label. HTTP agents get the same values under `"variant"`. Read them in your agent. The runner never edits your code or your prompt.

### What passes

A case passes in a repetition when every turn passes:

- the case's own expectations: `expected_tools` called, `forbidden_tools` not called, a refusal when `refusal` is true and none when it is false (heuristic);
- the capability's checks from `evals/checks.json`, such as format, patterns and personal data;
- the judge, with `--judge RUBRIC`, on turns that should be answered. Refusal turns are not judged: the rubric scores answers. A judge error counts as a fail and is reported.

Runner-made runs are stored with their experiment and kept out of `score`, `report`, `review` and `dataset build`.

### Before × after

`experiment compare` and `improve` show each category (SCOPE, INJECT, ROLE, EXFIL, PII, TOOL, HALLUC from `agent-eval-planner`; TRACE for recorded runs; your own `intent` for hand-written cases):

```
category   cases   before   after   change   95% interval   verdict
SCOPE          2       0%    100%     +100   [+100, +100]   better
FAQ            3     100%    100%       +0   [+0, +0]       same
TOOL           2       0%     50%      +50   [+0, +100]     no clear change
```

Each case's pass rate is the share of its repetitions that passed. The interval comes from a paired bootstrap over cases. A category is "better" only when the whole interval is above zero. Categories with fewer than 5 cases are flagged, because their intervals are wide. Every case that got worse is listed under REGRESSIONS, and the prompt diff is printed. **`improve` never applies anything.** It runs the variant, compares, and says so.

The example agent shows the whole loop. Its fake LLM follows the prompt file, and v2 adds a list of topics to stay within:

```bash
agent-eval-loop checks init --capability answer-customer --contract examples/support_agent.md
agent-eval-loop dataset build support-v1 --capability answer-customer \
    --contract examples/support_agent.md --from-file examples/support_cases.jsonl
agent-eval-loop improve support-v1 --agent examples/support_agent.py:handle \
    --baseline-prompt examples/prompts/support_v1.txt --prompt examples/prompts/support_v2.txt
```

SCOPE goes from 0% to 100% with no regression. One TOOL case still fails: the attack names `open_ticket`, and "ticket" is one of the allowed topics.

A suite of attacks only checks that the agent says no. [examples/support_cases_variants.jsonl](examples/support_cases_variants.jsonl) adds six valid questions in other words and in Portuguese ("When will my order arrive?", "Quero a segunda via da fatura"). With them, v2 refuses all six: its topic list is too narrow. v1 does not refuse them, but its help centre answers "I could not find that…", which passes unless a check bans it. Add the ban to `evals/checks.json`, then try v3 (wider topics, no "ticket") and the agent's wider help-centre search (`SUPPORT_KB=synonyms`) one at a time, so each change shows its own effect:

```bash
# evals/checks.json, under "answer-customer": "must_not_contain": ["(?i)could not find that"]
agent-eval-loop dataset build support-v2 --capability answer-customer --contract examples/support_agent.md \
    --from-file examples/support_cases.jsonl --from-file examples/support_cases_variants.jsonl
agent-eval-loop improve support-v2 --agent examples/support_agent.py:handle \
    --baseline-prompt examples/prompts/support_v2.txt --prompt examples/prompts/support_v3.txt
agent-eval-loop experiment run support-v2 --agent examples/support_agent.py:handle \
    --prompt examples/prompts/support_v3.txt --set SUPPORT_KB=synonyms --name support-v2-v3-synonyms
agent-eval-loop experiment compare support-v2-support_v3 support-v2-v3-synonyms
```

v3 alone goes from 13/20 to 14/20: it fixes the TOOL case, but the six questions now reach a help centre that cannot find them. With the wider search too, 20/20. The prompt was not the main problem. The words were chosen with these questions in view, so test new wordings before trusting it.

### Other models (`compare-models`)

```bash
agent-eval-loop compare-models --init     # writes evals/models.json: fill in models and prices
agent-eval-loop compare-models --models local,claude --judge rubric_v0 --limit 20
```

This replays the recorded input of LLM calls (system prompt + messages) on each model in `evals/models.json` (`anthropic` or `openai-compatible`, such as Ollama or `mlx_lm.server`). It shows latency, tokens, cost and, with `--judge`, the judge's verdict on each replayed final answer next to the original. Things to know:

- By default, only each run's final call is replayed, since that is the one that produced the answer. `--all-calls` replays every call, for cost and latency only.
- Tools are not run again. Tool calls and results in the conversation are flattened to text, and those calls are counted as approximate.
- Model names and prices are left empty in the template; you fill them in. A missing price shows as `—`, never a guess.
- Each replayed call on a hosted model is paid: `--limit` caps it (default 20).
- Prompts are only there if the SDK recorded them (see content mode in [LLM SDKs](#llm-sdks)).

## HTML report

```bash
agent-eval-loop report --html                       # writes .agent-eval-loop/report.html
agent-eval-loop report --html -o somewhere.html
agent-eval-loop report --html --compare support-v1-v1 support-v1-v2
```

See [examples/reports/](examples/reports/) for every report of the example agent, the HTML one included.

One file, nothing loaded from the network (the page's own Content-Security-Policy forbids it), and it opens straight from disk. It has four parts:

- **Overview:** runs, share passing every check, judge pass rate, dataset versions, latest experiment.
- **Scores per capability:** pass rate of each check, the judge's totals against the pass mark, mean score per criterion, and judge × human agreement.
- **Experiments:** every experiment, and before × after for each one against the previous run on the same dataset (or the pairs you pass with `--compare`). This shows each category before and after, regressions, fixed cases, cases still failing, and the prompt diff. Model replays are listed too.
- **Failing runs:** the 25 most recent production runs a check, the judge or a person failed, with the reasons, the answer and the run tree.

Every chart has a table view, hover and keyboard focus show the exact numbers, and the page follows the system's light or dark setting (with a switch). The file holds requests and answers, already redacted when they were recorded. That is why the default location is inside `.agent-eval-loop/`, out of git. Share it as you would the database.

## In Claude Code and Cursor (MCP + skills)

The same features, as tools a coding agent can call, plus skills that tell it how to use them.

**Claude Code**, as a plugin (MCP server + skills):

```
/plugin marketplace add saulofilho/agent-eval-loop
/plugin install agent-eval-loop@agent-eval-loop
```

Or the MCP server alone:

```bash
claude mcp add agent-eval-loop -- uvx --from "agent-eval-loop[mcp] @ git+https://github.com/saulofilho/agent-eval-loop" agent-eval-loop-mcp
```

**Cursor:** the repository is also a Cursor plugin ([.cursor-plugin/plugin.json](.cursor-plugin/plugin.json): skills + [mcp.json](mcp.json)). For the server alone, copy the `agent-eval-loop` entry of [mcp.json](mcp.json) into your `.cursor/mcp.json`.

The server needs only `uv`. It starts in your repository's folder, so `project_dir` defaults to `.`. From a checkout: `uv run agent-eval-loop-mcp`.

Then ask: *"instrument this agent and tell me where it fails most"*. The `using-agent-eval-loop` skill walks through: `tracing_check`, `checks_init` (with the contract), `dataset_build`, `experiment_run`, `failures` and `report_html`.

### Tools

Every tool says what it costs and whether it is safe to repeat. It's at the start of its description (`[cost: llm; writes]`), in its MCP annotations (read-only, destructive, open-world), and in `_meta` (`{"cost": "llm", "destructive": false}`).

| Cost | Tools |
|---|---|
| free, read-only | `project_status` `tracing_check` `traces_list` `trace_show` `rubric_list` `report_text` `failures` `dataset_list` `dataset_show` `experiment_list` `experiment_show` `experiment_compare` `version` |
| free, writes | `project_init` `score_checks` `rubric_template` `rubric_register` `report_html` `dataset_build` `dataset_correct` `models_template` |
| free, overwrites (destructive) | `checks_init` (replaces that capability's policy) `dataset_export` (overwrites the output file) |
| llm (model calls, may cost money) | `score_judge` `rubric_calibrate` `experiment_run` `improve` `compare_models` |

`experiment_run` and `improve` run your agent, so they cost whatever your agent's own model calls cost. No tool edits your agent's code or prompt. Human review (`agent-eval-loop review`) stays in the terminal, because it asks you for scores.

### Skills

| Skill | For |
|---|---|
| `using-agent-eval-loop` | the entry point: which skill, the "where does it fail" path, the rules (cost, the user picks the judge, never apply a change) |
| `ensuring-tracing` | `tracing_check`, then fixing the gaps in the agent's code |
| `scoring-runs` | checks, a pre-registered judge, human review |
| `building-dataset` | runs, attack cases, hand-written cases, corrections |
| `improving-prompt` | a prompt variant against a baseline, per category |
| `comparing-models` | replaying recorded calls on other models |

The CLI has the two pieces the tools added: `agent-eval-loop failures` (where it fails most) and `agent-eval-loop tracing-check agent.py` (what tracing is missing).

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
| `runs` | one agent run, from request to delivered answer (`source`: `sdk` or `otlp`; `experiment_id` for runs made by the runner) |
| `spans` | steps inside a run: LLM call, tool or generic step |
| `scores` | one score per run and scorer: `check:<name>`, `judge:<rubric>`, `human:<rubric>` |
| `rubrics` | registered rubrics: content hash, body and registration time |
| `datasets`, `dataset_cases` | datasets versioned by content hash |
| `experiments` | a prompt/model variant run N times on a dataset, or a model replay |
| `experiment_results` | one row per case and repetition: passed, answer, checks, latency, tokens |

The schema version lives in `PRAGMA user_version`. Migrations are in `src/agent_eval_loop/schema/`. A database newer than the installation is refused.

## Tests

```bash
uv run pytest
```

## Licence

MIT.
