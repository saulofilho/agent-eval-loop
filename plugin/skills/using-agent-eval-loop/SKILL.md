---
name: using-agent-eval-loop
description: >-
  Use when the user wants to evaluate or improve an LLM agent: find where it
  fails, score its answers, build test sets from real runs, try a prompt change,
  or compare models. Maps the request to the agent-eval-loop skills and MCP tools.
---

# Using agent-eval-loop

agent-eval-loop runs on the user's machine: traces → scores → datasets → experiments → before × after. Everything is stored in `.agent-eval-loop/` (out of git) and `evals/` (in git, next to the agent).

Start every session with `project_status`. If there is no project, `project_init`.

## Which skill

| The user wants… | Skill |
|---|---|
| to record what the agent does | `ensuring-tracing` |
| to know if answers are good: checks, a judge, human review | `scoring-runs` |
| a test set from real runs and/or attack cases | `building-dataset` |
| to try a prompt (or code) change and see if it helps | `improving-prompt` |
| to see whether another model would do | `comparing-models` |
| "where does my agent fail most?" | the path below |

## "Instrument this agent and tell me where it fails most"

1. `project_status` → `project_init` if needed.
2. `ensuring-tracing`: `tracing_check` on the agent file; fix the gaps in the code with the user's agreement; check again.
3. `checks_init` for the agent's capability. If there is a contract (system prompt or agent spec file), pass it: its tools become the allowed tools and its attack vectors are listed.
4. `dataset_build` with `contract=` (attack cases) and, if there are hand-written cases, `from_files=`. If production runs are already recorded and scored, add `from_traces=true`.
5. `experiment_run` against the agent's entry point (`file.py:function`), `repeat=1` first. This runs the user's agent: say so before you call it.
6. `failures` and `report_html`. Answer with the categories and checks that fail most, one example each, and the report path.

## Rules

- **Cost.** Every tool's description starts with `[cost: …]`. `llm` tools call a model (the judge, a compared model, or the user's agent). Say how many calls before calling one. Keep `limit` and `repeat` small until the user asks for more.
- **The user picks the judge model.** Never fill in `judge.model` or a model in `evals/models.json` yourself.
- **Never apply a change on your own.** `improve` and `experiment_compare` produce evidence. The user decides.
- **Rubrics are frozen when registered.** Ask the user to confirm a rubric before `rubric_register`.
- **The report and the database hold requests and answers** (redacted). Don't paste them anywhere outside the machine, or publish the HTML, without asking.
- A tool answer starting with `[failed` is an error: read it and fix the cause; don't retry blindly.
