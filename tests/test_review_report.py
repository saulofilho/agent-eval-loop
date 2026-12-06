import json

from agent_eval_loop import judge as judge_mod
from agent_eval_loop import report, review
from agent_eval_loop.cli import main
from agent_eval_loop.rubric import register

from conftest import make_run, rows, write_rubric


def setup_judged(project, fake_judge, outputs):
    conn = project.connect()
    rubric, _ = register(conn, write_rubric(project, fake_judge.url))
    ids = [make_run(project, output=o) for o in outputs]
    judge_mod.judge_runs(conn, rubric, ids)
    return conn, rubric, ids


def scripted(answers):
    answers = iter(answers)
    return lambda prompt: next(answers)


def test_candidates_are_judged_unreviewed_and_reproducible(project, fake_judge):
    conn, rubric, ids = setup_judged(project, fake_judge, [f"answer {i}" for i in range(6)])
    make_run(project)  # not judged
    a = review.candidates(conn, rubric, sample=3, seed=7)
    assert len(a) == 3 and set(a) <= set(ids)
    assert a == review.candidates(conn, rubric, sample=3, seed=7)
    assert len(review.candidates(conn, rubric, sample=50, seed=1)) == 6


def test_review_session_is_blind_and_saves(project, fake_judge):
    conn, rubric, ids = setup_judged(project, fake_judge, ["Go to Settings.", "I don't know."])
    shown = []
    # run 1: invalid input first, then 2,2,2,2,2. run 2: skip.
    summary = review.review(conn, rubric, ids, ask=scripted(["9", "2", "2", "2", "2", "2", "s"]),
                            show=shown.append)
    assert (summary.reviewed, summary.skipped) == (1, 1)
    text = "\n".join(shown)
    assert "Go to Settings." in text and "please type one of the levels" in text
    assert "fine" not in text and "judge" not in text.lower()   # judge reasons never shown
    [human] = rows(project, "SELECT * FROM scores WHERE scorer = 'human:rubric_v0'")
    assert human["value"] == 10 and human["passed"] == 1

    summary = review.review(conn, rubric, [ids[1]], ask=scripted(["q"]), show=lambda s: None)
    assert summary.quit and summary.reviewed == 0


def test_agreement_and_kappa(project, fake_judge):
    outputs = ["Fine answer"] * 3 + ["I don't know."] * 3
    conn, rubric, ids = setup_judged(project, fake_judge, outputs)
    # Humans agree on 5 of 6 pass/fail calls: they fail one answer the judge passed.
    human = [["2"] * 5, ["2"] * 5, ["0"] * 5, ["0"] * 5, ["0"] * 5, ["0"] * 5]
    for run_id, answers in zip(ids, human):
        review.review(conn, rubric, [run_id], ask=scripted(answers), show=lambda s: None)
    a = review.agreement(conn, rubric.id)
    assert a.n == 6 and round(a.pass_agreement, 3) == round(5 / 6, 3)
    # judge pass rate 1/2, human pass rate 1/3 -> pe = 1/2; kappa = (5/6 - 1/2) / (1/2)
    assert round(a.kappa, 3) == round((5 / 6 - 0.5) / 0.5, 3)
    assert a.criteria["grounded"]["exact"] == 5 / 6
    assert a.criteria["grounded"]["mean_abs_diff"] == 2 / 6


def test_report_text(project, fake_judge):
    conn, rubric, ids = setup_judged(project, fake_judge, ["Good", "I don't know."])
    make_run(project, capability="billing", output="Your invoice is in Billing.")
    from agent_eval_loop.evalconfig import ChecksConfig
    from agent_eval_loop.scoring import score_checks

    score_checks(conn, ChecksConfig(), ids)
    text = report.build(conn)
    assert "━━ support" in text and "━━ billing" in text
    assert "checks: 2/2 runs pass every check (100%)" in text
    assert "judge rubric_v0: 2/2 runs judged, pass 1/2 (50%), mean total 5.0" in text
    assert "checks: none yet" in text                      # billing
    assert "no human reviews yet" in text
    assert "billing" not in report.build(conn, capability="support")
    assert report.build(conn, capability="nope") == "No finished runs to report on."


def test_full_cli_flow(project, fake_judge, monkeypatch, capsys):
    root = str(project.root)
    make_run(project, output="before registration")
    assert main(["checks", "init", "--capability", "support", "--tools", "search,open_ticket",
                 "-C", root]) == 0
    policy = json.loads((project.root / "evals" / "checks.json").read_text())["capabilities"]
    assert policy["support"]["allowed_tools"] == ["search", "open_ticket"]

    assert main(["rubric", "init", "-C", root]) == 0
    assert main(["rubric", "register", "rubric_v0", "-C", root]) == 1   # judge not chosen
    assert "Choose the judge" in capsys.readouterr().err
    write_path = project.root / "evals" / "rubrics" / "rubric_v0.json"
    write_path.unlink()
    write_rubric(project, fake_judge.url)
    assert main(["rubric", "register", "rubric_v0", "-C", root]) == 0
    assert main(["rubric", "list", "-C", root]) == 0
    assert "rubric_v0" in capsys.readouterr().out

    make_run(project, output="Go to Settings → Security.",
             tools=[("search", {"q": "pw"}, [], None), ("delete_all", {}, None, None)])
    make_run(project, output="I don't know.")
    assert main(["score", "--judge", "rubric_v0", "-C", root]) == 0
    out = capsys.readouterr().out
    assert "Checks: 3 run(s) scored" in out and "allowed_tools: 1 failure(s)" in out
    assert "left out 1 run(s)" in out
    assert "Judge rubric_v0: 2 judged, 1 passed, 0 error(s)" in out

    assert main(["rubric", "calibrate", "rubric_v0", "-C", root]) == 0
    assert "failed all three" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", scripted(["2"] * 5 + ["0"] * 5))
    assert main(["review", "rubric_v0", "--sample", "5", "--seed", "1", "-C", root]) == 0
    assert "Saved 2 review(s)" in capsys.readouterr().out

    assert main(["report", "-C", root]) == 0
    text = capsys.readouterr().out
    assert "2 runs reviewed by a person" in text and "fewer than 10 reviews" in text

    body = json.loads(write_path.read_text())
    body["context"] = "edited later"
    write_path.write_text(json.dumps(body))
    assert main(["score", "--judge", "rubric_v0", "-C", root]) == 1
    assert "rubric_v1.json" in capsys.readouterr().err
