---
name: ensuring-tracing
description: >-
  Use when an agent's runs are not being recorded, or before evaluating an agent:
  checks its source for agent-eval-loop tracing and fixes the gaps (init, run,
  deliver, tools, LLM calls).
---

# Ensuring tracing

Goal: every request the agent handles becomes one run with its tool calls, LLM calls and the delivered answer.

1. `project_status`; `project_init` if there is no project.
2. `tracing_check` with the agent's main Python file. It reads the source and lists what is missing, each with a fix. It never edits.
3. Make the fixes in the code, with the user's agreement. The shape:
   - `import agent_eval_loop as loop` and `loop.init()` once at startup;
   - each request inside `with loop.run(name, intent=question, capability="…") as run:`;
   - `run.deliver(answer)` with the final answer (this is what gets scored);
   - `@loop.tool()` on each tool function;
   - LLM calls: `openai` is recorded automatically; `anthropic` needs `opentelemetry-sdk` and `ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content` to keep prompts; anything else goes in `with loop.span("llm.call", "llm", model=…) as s:`.
4. `tracing_check` again until it says "Fully traced".
5. Run the agent once (the user's usual way, or `experiment_run` later), then `traces_list` and `trace_show` to confirm the tree looks right.

Agents in other languages: tell the user about `agent-eval-loop serve` (OpenTelemetry, OTLP/HTTP JSON on port 4318). It is a long-running server, so the user starts it in a terminal.

Don't turn redaction off (`init(redact=False)`) unless the user asks.
