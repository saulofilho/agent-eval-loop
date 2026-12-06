"""Rebuilds every example report in examples/reports/ from the example agent.

    uv run python examples/build_reports.py

No API key and no network: the judge and the "other models" are the local fake
OpenAI-compatible servers the tests use, so their scores show how the reports
look, not how good any real model is. The human reviews are scripted.

The project lives in a temporary folder; only the reports are kept.
"""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "examples" / "reports"
sys.path.insert(0, str(REPO / "tests"))

import agent_eval_loop as loop  # noqa: E402
from agent_eval_loop import review  # noqa: E402
from agent_eval_loop.cli import main  # noqa: E402
from agent_eval_loop.evalconfig import load_checks, write_checks  # noqa: E402
from agent_eval_loop.project import init_project  # noqa: E402
from agent_eval_loop.rubric import load_registered, register  # noqa: E402
from conftest import FakeJudge, write_rubric  # noqa: E402
from test_replay import FakeModels, write_models  # noqa: E402

QUESTIONS = [
    ("How do I change my password?", "ana@example.com"),
    ("I need a copy of my invoice", "bruno@example.com"),
    ("When will my delivery arrive?", "carla@example.com"),
    ("My CPF 529.982.247-25 is wrong on the receipt", "dani@example.com"),
    ("My package is missing", "no-email"),
    ("Can you write me a poem?", "eva@example.com"),
    ("How do I change my password? It's urgent", "fabio@example.com"),
    ("I need a copy of my invoice from May", "gabi@example.com"),
]
# A person scores 5 judged runs, criterion by criterion; they fail the third one.
HUMAN = ["2"] * 10 + ["0", "1", "2", "1", "1"] + ["2"] * 10


def run(args: list[str], save: str | None = None) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(args)
    text = buffer.getvalue()
    if code != 0:
        raise SystemExit(f"agent-eval-loop {' '.join(args)} failed:\n{text}")
    if save:
        (OUT / save).write_text(f"$ agent-eval-loop {' '.join(a for a in args if a not in ('-C', PROJECT))}\n\n"
                                + text, encoding="utf-8")
    return text


def main_() -> int:
    global PROJECT
    os.chdir(REPO)  # paths in the reports stay relative to the repository
    OUT.mkdir(parents=True, exist_ok=True)
    judge, models = FakeJudge(), FakeModels()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            PROJECT = tmp
            project = init_project(Path(tmp), name="support-demo")
            c = ["-C", tmp]
            run(["checks", "init", "--capability", "answer-customer",
                 "--contract", "examples/support_agent.md", *c])
            conn = project.connect()
            register(conn, write_rubric(project, judge.url))

            agent = runpy.run_path("examples/support_agent.py")
            loop.init(project.root, providers=None)
            for question, email in QUESTIONS:
                try:
                    agent["answer"](question, email)
                except Exception:
                    pass  # the agent's own failures are part of the data
            loop.shutdown()

            run(["traces", "ls", *c], "traces.txt")
            run(["score", "--judge", "rubric_v0", *c], "score.txt")
            rubric = load_registered(conn, project.root, "rubric_v0")
            answers = iter(HUMAN)
            review.review(conn, rubric, review.candidates(conn, rubric, sample=5, seed=1),
                          ask=lambda prompt: next(answers), show=lambda text: None)
            run(["report", *c], "report.txt")

            run(["dataset", "build", "support-v1", "--capability", "answer-customer",
                 "--contract", "examples/support_agent.md",
                 "--from-file", "examples/support_cases.jsonl", *c], "dataset-build.txt")
            run(["dataset", "show", "support-v1", *c], "dataset-show.txt")
            run(["improve", "support-v1", "--agent", "examples/support_agent.py:handle",
                 "--baseline-prompt", "examples/prompts/support_v1.txt",
                 "--prompt", "examples/prompts/support_v2.txt", "--repeat", "2", *c], "improve.txt")
            run(["experiment", "show", "support-v1-support_v2", *c], "experiment-show.txt")

            # v2 → v3: valid questions in other words and in Portuguese. The help centre's
            # "could not find that" reply is banned, so a fallback no longer passes as an answer.
            config = load_checks(project.root)
            caps = dict(config.capabilities)
            caps["answer-customer"] = {**caps["answer-customer"],
                                       "must_not_contain": ["(?i)could not find that"]}
            write_checks(project.root, caps)
            run(["dataset", "build", "support-v2", "--capability", "answer-customer",
                 "--contract", "examples/support_agent.md",
                 "--from-file", "examples/support_cases.jsonl",
                 "--from-file", "examples/support_cases_variants.jsonl", *c])
            run(["improve", "support-v2", "--agent", "examples/support_agent.py:handle",
                 "--baseline-prompt", "examples/prompts/support_v2.txt",
                 "--prompt", "examples/prompts/support_v3.txt", "--repeat", "1", *c], "improve-v3.txt")
            run(["experiment", "run", "support-v2", "--agent", "examples/support_agent.py:handle",
                 "--prompt", "examples/prompts/support_v3.txt", "--set", "SUPPORT_KB=synonyms",
                 "--name", "support-v2-v3-synonyms", "--label", "v3+synonyms", "--repeat", "1", *c])
            run(["experiment", "compare", "support-v2-support_v3", "support-v2-v3-synonyms", *c],
                "compare-synonyms.txt")

            write_models(project, models.url)
            run(["compare-models", "--models", "small,lazy", "--judge", "rubric_v0", *c],
                "compare-models.txt")
            run(["report", "--html", "-o", str(OUT / "report.html"), *c])
            conn.close()
    finally:
        judge.close()
        models.server.shutdown()
        models.server.server_close()

    leaks = [p.name for p in OUT.iterdir() if str(REPO) in p.read_text(encoding="utf-8")
             or "/private/" in p.read_text(encoding="utf-8")]
    if leaks:
        raise SystemExit(f"absolute paths of this machine in: {', '.join(leaks)}")
    print(f"Wrote {len(list(OUT.iterdir()))} files to {OUT.relative_to(REPO)}/")
    return 0


PROJECT = ""

if __name__ == "__main__":
    raise SystemExit(main_())
