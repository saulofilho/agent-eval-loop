---
name: building-dataset
description: >-
  Use when the user wants a test set for their agent: from approved production
  runs, from attack cases generated from the agent contract, from hand-written
  cases, or corrected failures. Datasets are validated and versioned.
---

# Building a dataset

A dataset version is a list of cases in agent-eval-planner's `native` format, validated before it is saved and identified by its content hash.

1. Pick the sources:
   - `from_traces=true`: scored production runs. Approved = a person passed it, or every check and the judge passed it. Filters: `capability`, `min_score`, `since`/`until`, `failures_only`, `all_outcomes`, `limit`.
   - `contract=…`: attack cases from the agent contract (scope, injection, role, exfiltration, PII, tool misuse, hallucination).
   - `from_files=[…]`: hand-written native JSONL cases.
2. Failed runs only enter with a correction. Ask the user for the right answer and record it with `dataset_correct`, in their words.
3. `dataset_build NAME …`. If validation refuses it, nothing is saved: read the errors (usually a tool outside the allowed list in `evals/checks.json`) and fix the cause.
4. `dataset_show` to confirm what is in it. Building the same content again finds the same version; anything else is a new version, never an overwrite.
5. `dataset_export` only when the user wants the JSONL file somewhere (it overwrites that path).
