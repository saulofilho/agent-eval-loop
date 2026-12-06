---
name: improving-prompt
description: >-
  Use when the user wants to change an agent's prompt (or code, or model) and
  know whether it helped: runs the same dataset before and after and compares
  per category with a confidence interval. Never applies the change itself.
---

# Improving a prompt

1. The agent must read its prompt from `AGENT_EVAL_LOOP_PROMPT` (a file path) when set. If it doesn't, propose that small change to the user first. Model and other settings arrive as `AGENT_EVAL_LOOP_MODEL` and the `env` items.
2. Pick the target from evidence: `failures` or `experiment_show` on the latest run. Name the category and cases the change should fix.
3. Write the new prompt to a new file (e.g. `prompts/v2.txt`); never overwrite the current one.
4. Tell the user this runs their agent `repeat` × cases times. Then `improve` with `baseline=` (an existing experiment) or `baseline_prompt=` (the current prompt file). Use `categories=` to stay small while iterating, then a full run.
5. Report: the categories that are "better" (whole interval above zero), every REGRESSION, and the cases still failing. With fewer than 5 cases in a category, say the interval is wide.
6. Stop there. The user decides whether to adopt the prompt; you don't copy it over the current one unless asked.
