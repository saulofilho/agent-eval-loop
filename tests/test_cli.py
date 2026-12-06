import json

import pytest

from agent_eval_loop import __version__, store
from agent_eval_loop.cli import main
from agent_eval_loop.errors import Error
from agent_eval_loop.project import DIR_NAME, find_project, init_project


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_command_prints_help(capsys):
    assert main([]) == 2
    assert "init" in capsys.readouterr().out


def test_init_creates_project(tmp_path, capsys):
    assert main(["init", str(tmp_path), "--name", "suporte"]) == 0
    folder = tmp_path / DIR_NAME
    config = json.loads((folder / "config.json").read_text())
    assert config["name"] == "suporte"
    assert (folder / ".gitignore").read_text() == "*\n"
    assert "suporte" in capsys.readouterr().out


def test_init_defaults_name_to_folder(tmp_path):
    project = init_project(tmp_path)
    assert project.name == tmp_path.name


def test_init_twice_fails(tmp_path, capsys):
    assert main(["init", str(tmp_path)]) == 0
    assert main(["init", str(tmp_path)]) == 1
    assert "Já existe" in capsys.readouterr().err


def test_init_missing_folder_fails(tmp_path, capsys):
    assert main(["init", str(tmp_path / "nada")]) == 1
    assert "não encontrada" in capsys.readouterr().err


def test_status_from_subfolder(tmp_path, capsys):
    init_project(tmp_path, name="suporte")
    sub = tmp_path / "src" / "agente"
    sub.mkdir(parents=True)
    capsys.readouterr()
    assert main(["status", str(sub)]) == 0
    out = capsys.readouterr().out
    assert "suporte" in out
    assert f"v{store.latest_version()}" in out
    assert "execuções    0" in out


def test_status_without_project_fails(tmp_path, capsys):
    assert main(["status", str(tmp_path)]) == 1
    assert "agent-eval-loop init" in capsys.readouterr().err


def test_find_project_rejects_bad_config(tmp_path):
    folder = tmp_path / DIR_NAME
    folder.mkdir()
    (folder / "config.json").write_text("{not json")
    with pytest.raises(Error, match="ilegível"):
        find_project(tmp_path)
