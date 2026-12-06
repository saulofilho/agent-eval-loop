---
name: comparing-models
description: >-
  Use when the user asks whether another model (cheaper, local, newer) would do
  the job: replays recorded LLM calls on the models they list and compares
  latency, tokens, cost and the judge's verdict.
---

# Comparing models

1. `models_template` writes `evals/models.json`. **The user fills in** each model (provider `anthropic` or `openai-compatible` with `base_url`, e.g. Ollama or `mlx_lm.server`) and its prices. Don't fill in model names or prices yourself: a missing price shows as `—`.
2. Say the cost: each replayed call on a hosted model is paid, up to `limit` per model, plus one judge call each with `judge`.
3. `compare_models` with `models=[…]`, `judge=` a registered rubric, and a small `limit` first.
4. Read the table to the user: judge pass rate and mean, latency, tokens, cost, next to the original.
5. Say the limits: tools are not run again (tool messages are flattened to text and counted as "approximate"), and only each run's final call is judged.

To try a model inside the real agent, with its tools, use `improving-prompt` with `model=` instead.
