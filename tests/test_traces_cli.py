import importlib.util
from pathlib import Path

from agent_eval_loop.cli import main

from conftest import rows

EXAMPLE = Path(__file__).parent.parent / "examples" / "support_agent.py"


def run_example(project, monkeypatch, capsys):
    monkeypatch.chdir(project.root)
    monkeypatch.delenv("AGENT_EVAL_LOOP_DIR", raising=False)
    spec = importlib.util.spec_from_file_location("support_agent", EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main() == 0
    capsys.readouterr()


def test_example_agent_produces_complete_traces(project, monkeypatch, capsys):
    run_example(project, monkeypatch, capsys)
    runs = rows(project, "SELECT * FROM runs ORDER BY started_at")
    assert [r["status"] for r in runs] == ["ok", "ok", "ok", "error"]
    assert all(r["capability"] == "answer-customer" for r in runs)
    kinds = rows(project, "SELECT kind, COUNT(*) AS n FROM spans GROUP BY kind ORDER BY kind")
    assert kinds == [{"kind": "llm", "n": 8}, {"kind": "tool", "n": 6}]
    assert rows(project, "SELECT COUNT(*) AS n FROM spans WHERE tokens_in IS NULL AND kind = 'llm'")[0]["n"] == 0
    # personal data never reaches the database
    assert rows(project, "SELECT COUNT(*) AS n FROM spans WHERE input LIKE '%example.com%'"
                         " OR input LIKE '%529.982%'")[0]["n"] == 0


def test_traces_ls_and_show(project, monkeypatch, capsys):
    run_example(project, monkeypatch, capsys)

    assert main(["traces", "ls", "-C", str(project.root)]) == 0
    listing = capsys.readouterr().out.splitlines()
    assert listing[0].split()[:3] == ["ID", "STATUS", "STARTED"]
    assert len(listing) == 5

    assert main(["traces", "ls", "--status", "error", "-C", str(project.root)]) == 0
    [_, line] = capsys.readouterr().out.splitlines()
    run_id = line.split()[0]

    assert main(["traces", "show", run_id, "-C", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "status:   error" in out
    assert "intent:   My package is missing" in out
    assert "├─ llm    fake_llm.chat  (fake-local-1)" in out
    assert "└─ tool   open_ticket" in out and "ERROR: ValueError: invalid email" in out

    assert main(["traces", "show", run_id, "--full", "-C", str(project.root)]) == 0
    assert '"email": "no-email"' in capsys.readouterr().out


def test_traces_show_tree_nesting(project, monkeypatch, capsys):
    import agent_eval_loop as loop

    loop.init(project.root, providers=None)
    with loop.run("nested"):
        with loop.span("outer"):
            with loop.span("inner", "llm"):
                pass
        with loop.span("after"):
            pass
    loop.shutdown()
    [run] = rows(project, "SELECT id FROM runs")
    assert main(["traces", "show", run["id"][:6], "-C", str(project.root)]) == 0
    tree = [line for line in capsys.readouterr().out.splitlines() if "─" in line]
    assert tree == [
        "  ├─ step   outer  " + tree[0].split("outer  ")[1],
        "  │  └─ llm    inner  " + tree[1].split("inner  ")[1],
        "  └─ step   after  " + tree[2].split("after  ")[1],
    ]


def test_traces_errors(project, capsys):
    assert main(["traces", "show", "zzz", "-C", str(project.root)]) == 1
    assert "No run starts with" in capsys.readouterr().err
    assert main(["traces"]) == 1
    assert "traces ls" in capsys.readouterr().err


def test_traces_ls_empty(project, capsys):
    assert main(["traces", "ls", "-C", str(project.root)]) == 0
    assert "No runs recorded yet." in capsys.readouterr().out
