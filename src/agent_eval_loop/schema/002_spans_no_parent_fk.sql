-- Version 2.
-- 1. spans.parent_id is no longer a foreign key: OTLP batches can deliver a child before its parent.
-- 2. runs.source says where the run came from: the in-process SDK or the OTLP receiver.

CREATE TABLE spans_v2 (
    id          TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    parent_id   TEXT,
    kind        TEXT NOT NULL CHECK (kind IN ('llm', 'tool', 'step')),
    name        TEXT NOT NULL,
    model       TEXT,
    input       TEXT,
    output      TEXT,
    tokens_in   INTEGER,
    tokens_out  INTEGER,
    error       TEXT,
    attributes  TEXT,
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);
INSERT INTO spans_v2 SELECT id, run_id, parent_id, kind, name, model, input, output,
    tokens_in, tokens_out, error, attributes, started_at, ended_at FROM spans;
DROP TABLE spans;
ALTER TABLE spans_v2 RENAME TO spans;
CREATE INDEX spans_run ON spans(run_id, started_at);
CREATE INDEX spans_parent ON spans(parent_id);

ALTER TABLE runs ADD COLUMN source TEXT NOT NULL DEFAULT 'sdk'
    CHECK (source IN ('sdk', 'otlp'));
