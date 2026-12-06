-- Initial schema (version 1). Times in ISO 8601 UTC, JSON in TEXT columns.

CREATE TABLE projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- One agent run from start to end (one request, one delivered answer).
CREATE TABLE runs (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    capability      TEXT,
    intent          TEXT,
    conversation_id TEXT,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'ok', 'error')),
    output          TEXT,          -- JSON: what run.deliver() received
    metadata        TEXT,          -- JSON
    started_at      TEXT NOT NULL,
    ended_at        TEXT
);
CREATE INDEX runs_project_started ON runs(project_id, started_at);
CREATE INDEX runs_conversation ON runs(conversation_id);

-- Steps inside a run: an LLM call, a tool call or a generic step.
CREATE TABLE spans (
    id          TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    parent_id   TEXT REFERENCES spans(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN ('llm', 'tool', 'step')),
    name        TEXT NOT NULL,
    model       TEXT,
    input       TEXT,              -- JSON
    output      TEXT,              -- JSON
    tokens_in   INTEGER,
    tokens_out  INTEGER,
    error       TEXT,
    attributes  TEXT,              -- JSON
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);
CREATE INDEX spans_run ON spans(run_id, started_at);

-- Scores given to a run. One row per scorer (check or judge).
CREATE TABLE scores (
    id              TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    scorer          TEXT NOT NULL,  -- e.g. 'check:forbidden_tools', 'judge:rubric_v0', 'human'
    rubric_version  TEXT,
    value           REAL,
    passed          INTEGER CHECK (passed IN (0, 1)),
    detail          TEXT,           -- JSON
    created_at      TEXT NOT NULL
);
CREATE INDEX scores_run ON scores(run_id);

-- Datasets versioned by content hash. A version is never overwritten.
CREATE TABLE datasets (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    case_count    INTEGER NOT NULL DEFAULT 0,
    source        TEXT,             -- JSON: filters used to build it
    created_at    TEXT NOT NULL,
    UNIQUE (project_id, name, content_hash)
);

CREATE TABLE dataset_cases (
    dataset_id  TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    body        TEXT NOT NULL,      -- JSON: one case in agent-eval-planner native format
    run_id      TEXT REFERENCES runs(id) ON DELETE SET NULL,
    PRIMARY KEY (dataset_id, position)
);

-- Experiment: (prompt/code variant, model, dataset), run N times.
CREATE TABLE experiments (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    dataset_id   TEXT REFERENCES datasets(id) ON DELETE SET NULL,
    variant      TEXT NOT NULL,     -- JSON: prompt version, model, parameters
    repetitions  INTEGER NOT NULL DEFAULT 1 CHECK (repetitions >= 1),
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'running', 'done', 'error')),
    summary      TEXT,              -- JSON
    created_at   TEXT NOT NULL
);
