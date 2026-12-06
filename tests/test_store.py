import sqlite3

import pytest

from agent_eval_loop import store
from agent_eval_loop.errors import Error
from agent_eval_loop.project import init_project, now


@pytest.fixture
def conn(tmp_path):
    project = init_project(tmp_path, name="p")
    c = project.connect()
    yield c, project
    c.close()


def test_migrate_creates_all_tables(tmp_path):
    c = store.connect(tmp_path / "x.db")
    assert store.migrate(c) == store.latest_version() >= 1
    assert set(store.counts(c)) == set(store.TABLES)
    # Rodar de novo não faz nada.
    assert store.migrate(c) == store.latest_version()


def test_newer_database_is_refused(tmp_path):
    c = store.connect(tmp_path / "x.db")
    c.execute(f"PRAGMA user_version = {store.latest_version() + 1}")
    with pytest.raises(Error, match="mais nova"):
        store.migrate(c)


def test_project_row_exists(conn):
    c, project = conn
    row = c.execute("SELECT id, name FROM projects").fetchone()
    assert (row["id"], row["name"]) == (project.id, "p")


def test_run_span_score_roundtrip_and_cascade(conn):
    c, project = conn
    t = now()
    with c:
        c.execute(
            "INSERT INTO runs (id, project_id, name, started_at) VALUES ('r1', ?, 'suporte', ?)",
            (project.id, t),
        )
        c.execute(
            "INSERT INTO spans (id, run_id, kind, name, started_at) VALUES ('s1', 'r1', 'llm', 'chat', ?)",
            (t,),
        )
        c.execute(
            "INSERT INTO spans (id, run_id, parent_id, kind, name, started_at)"
            " VALUES ('s2', 'r1', 's1', 'tool', 'search', ?)",
            (t,),
        )
        c.execute(
            "INSERT INTO scores (id, run_id, scorer, value, passed, created_at)"
            " VALUES ('n1', 'r1', 'check:forbidden_tools', 1, 1, ?)",
            (t,),
        )
    assert store.counts(c)["spans"] == 2
    with c:
        c.execute("DELETE FROM runs WHERE id = 'r1'")
    totals = store.counts(c)
    assert totals["spans"] == totals["scores"] == 0


def test_span_kind_is_checked(conn):
    c, project = conn
    t = now()
    c.execute(
        "INSERT INTO runs (id, project_id, name, started_at) VALUES ('r1', ?, 'x', ?)",
        (project.id, t),
    )
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "INSERT INTO spans (id, run_id, kind, name, started_at) VALUES ('s1', 'r1', 'banana', 'x', ?)",
            (t,),
        )


def test_dataset_version_is_unique(conn):
    c, project = conn
    t = now()
    sql = "INSERT INTO datasets (id, project_id, name, content_hash, created_at) VALUES (?, ?, 'd', 'abc', ?)"
    c.execute(sql, ("d1", project.id, t))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(sql, ("d2", project.id, t))
