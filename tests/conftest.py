import json

import pytest

import agent_eval_loop as loop
from agent_eval_loop import tracing
from agent_eval_loop.project import init_project


@pytest.fixture
def project(tmp_path):
    return init_project(tmp_path, name="demo")


@pytest.fixture
def traced(project):
    """SDK on, pointed at a fresh project, no provider instrumentation."""
    assert loop.init(project.root, providers=None)
    yield project
    loop.shutdown()


@pytest.fixture(autouse=True)
def _sdk_off_after_test():
    yield
    tracing.shutdown()


def rows(project, sql, *args):
    conn = project.connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def loads(value):
    return None if value is None else json.loads(value)
