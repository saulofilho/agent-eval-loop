# Example reports

What agent-eval-loop prints and writes for the [example agent](../support_agent.py), saved here so you can see the reports without running anything. Open [report.html](report.html) in a browser; it needs no network.

| File | Command |
|---|---|
| [traces.txt](traces.txt) | `traces ls` |
| [score.txt](score.txt) | `score --judge rubric_v0` |
| [report.txt](report.txt) | `report` (text) |
| [dataset-build.txt](dataset-build.txt) | `dataset build support-v1 --contract … --from-file …` |
| [dataset-show.txt](dataset-show.txt) | `dataset show support-v1` |
| [improve.txt](improve.txt) | `improve` from prompt v1 to v2 |
| [experiment-show.txt](experiment-show.txt) | `experiment show support-v1-support_v2` |
| [improve-v3.txt](improve-v3.txt) | `improve` from prompt v2 to v3, with the valid-question variants |
| [compare-synonyms.txt](compare-synonyms.txt) | `experiment compare`: v3 alone × v3 with `SUPPORT_KB=synonyms` |
| [compare-models.txt](compare-models.txt) | `compare-models --judge rubric_v0` |
| [report.html](report.html) | `report --html` |

**What is real and what is not.** The example agent, its prompts, the attack cases from `agent-eval-planner` and every check are real. The judge and the "other models" are local fake servers (the ones the tests use), and the five human reviews are scripted. So the judge scores, the judge × human agreement and the model comparison only show how those reports look, not how good any model is. Emails and the CPF in the example questions were redacted before they were stored, as in real use.

Rebuild them all with:

```bash
uv run python examples/build_reports.py
```

The script works in a temporary project, writes only into this folder, and refuses to finish if a report contains an absolute path from your machine.
