import re
from html.parser import HTMLParser
from pathlib import Path

from agent_eval_loop import htmlreport
from agent_eval_loop.cli import main
from agent_eval_loop.scoring import save_score

from conftest import make_run

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class Collect(HTMLParser):
    """Parses the page (it must be well-formed enough to parse) and lists external references."""

    def __init__(self):
        super().__init__()
        self.external: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith("#"):
                self.external.append(value)


def parse(page: str) -> Collect:
    c = Collect()
    c.feed(page)
    return c


def test_empty_project_report(project):
    conn = project.connect()
    page = htmlreport.build(project, conn)
    assert page.startswith("<!DOCTYPE html>")
    assert "No finished runs yet." in page and "No experiments yet" in page
    assert parse(page).external == []


def test_report_escapes_recorded_text(project):
    rid = make_run(project, intent='<script>alert("x")</script>', output="<img src=x onerror=alert(1)>")
    conn = project.connect()
    with conn:
        save_score(conn, run_id=rid, scorer="check:delivered", value=0, passed=False,
                   detail={"reason": "<b>bad</b>"})
    page = htmlreport.build(project, conn)
    assert '<script>alert("x")' not in page and "&lt;script&gt;alert" in page
    assert "<img src=x" not in page and "&lt;img src=x" in page
    assert "&lt;b&gt;bad&lt;/b&gt;" in page
    assert parse(page).external == []          # nothing loads from the network
    assert "default-src 'none'" in page         # and the page says so to the browser


def test_scores_experiments_and_failing_runs(project, capsys):
    root = str(project.root)
    good = make_run(project, output="Go to Settings.")
    bad = make_run(project, intent="Who am I?", output="no idea")
    conn = project.connect()
    with conn:
        save_score(conn, run_id=good, scorer="check:delivered", value=1, passed=True, detail={"reason": "ok"})
        save_score(conn, run_id=bad, scorer="check:delivered", value=0, passed=False,
                   detail={"reason": "no final answer was delivered"})
        for rid, total, ok in ((good, 10, True), (bad, 3, False)):
            save_score(conn, run_id=rid, scorer="judge:rubric_v0", value=total, passed=ok,
                       detail={"criteria": {"grounded": {"reason": "r", "score": 2 if ok else 0}},
                               "post_hoc": True})
    main(["checks", "init", "--capability", "answer-customer",
          "--contract", str(EXAMPLES / "support_agent.md"), "-C", root])
    main(["dataset", "build", "support-v1", "--contract", str(EXAMPLES / "support_agent.md"),
          "--from-file", str(EXAMPLES / "support_cases.jsonl"), "--capability", "answer-customer", "-C", root])
    main(["improve", "support-v1", "--agent", f"{EXAMPLES / 'support_agent.py'}:handle",
          "--baseline-prompt", str(EXAMPLES / "prompts" / "support_v1.txt"),
          "--prompt", str(EXAMPLES / "prompts" / "support_v2.txt"), "--repeat", "1", "-C", root])
    capsys.readouterr()

    assert main(["report", "--html", "-C", root]) == 0
    out = capsys.readouterr().out
    target = project.dir / "report.html"
    assert str(target) in out and "out of git" in out
    page = target.read_text()
    assert parse(page).external == []
    # scores
    assert "Judge rubric_v0: 1/2 pass (50%)" in page
    assert "2 score(s) are post hoc" in page
    assert "delivered: 1/2 · 50%" in page                    # meter row tooltip
    # experiments: the dumbbell and its table view agree
    assert "support-v1-support_v1 → support-v1-support_v2" in page
    assert re.search(r"SCOPE: 0% → 100% \(better\)", page)
    assert "<td>SCOPE</td><td class=num>2</td><td class=num>0%</td><td class=num>100%</td>" in page
    assert "no regression: no case got worse" in page
    assert "Topics: password" in page                         # the prompt diff
    # failing runs: the production run, not the runner's runs
    assert "Who am I?" in page and "no final answer was delivered" in page
    assert page.count('<details class="run">') == 1


def test_report_options(project, capsys, tmp_path):
    root = str(project.root)
    assert main(["report", "-o", "x.html", "-C", root]) == 1
    assert "--html" in capsys.readouterr().err
    assert main(["report", "--html", "--compare", "a", "b", "-C", root]) == 1
    assert "No experiment named 'a'" in capsys.readouterr().err
    out = tmp_path / "r.html"
    assert main(["report", "--html", "-o", str(out), "-C", root]) == 0
    assert out.read_text().startswith("<!DOCTYPE html>")
    assert "out of git" not in capsys.readouterr().out


def test_comparison_pairs():
    tests = [{"name": n, "dataset": d, "status": "done"} for n, d in
             [("a1", "a"), ("b1", "b"), ("a2", "a"), ("a3", "a")]]
    assert htmlreport.comparison_pairs(tests, None) == [("a2", "a3"), ("a1", "a2")]
    assert htmlreport.comparison_pairs(tests, [("b1", "a1")]) == [("b1", "a1")]
