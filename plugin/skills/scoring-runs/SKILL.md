---
name: scoring-runs
description: >-
  Use when the user wants recorded agent runs scored: deterministic checks,
  an LLM judge with a pre-registered rubric, blind human review, and the
  per-capability report.
---

# Scoring runs

Two layers, in this order: free checks first, then the judge.

## Checks (free)

1. `checks_init` for each capability (`tools=` or `contract=`). It replaces that capability's entry in `evals/checks.json`, so read the file first if it exists.
2. Suggest extra keys from what the agent must do: `forbidden_tools`, `expected_tools`, `output`, `must_not_contain`, `refusal`, `allowed_domains`. Edit `evals/checks.json` with the user.
3. `score_checks`, then `report_text`.

## Judge (cost: llm)

1. `rubric_template`. Fill in `context`, criteria and the pass mark with the user. **The user picks the judge provider and model** (a local `openai-compatible` endpoint such as Ollama keeps it free and on the machine). Don't judge with the model under test.
2. Show the rubric; on the user's OK, `rubric_register`. It is frozen from then on: changes mean `rubric_v1`.
3. Optional: `rubric_calibrate` (3 calls). All three must fail; if not, the rubric is too lenient.
4. `score_judge` with a small `limit` first. It only judges runs that started after registration.
5. `report_text`. A judge error is reported as an error, never as a score.

## Human review

`agent-eval-loop review RUBRIC --sample 10` is interactive: the user runs it in a terminal and scores blind. Then `report_text` shows judge × human agreement (Cohen's kappa). Under 10 reviews it is only a rough sign.
