-- Version 3.
-- 1. rubrics: a rubric is registered (frozen) before it judges anything.
-- 2. One score per (run, scorer): re-scoring replaces, it never piles up.

CREATE TABLE rubrics (
    id             TEXT PRIMARY KEY,   -- e.g. 'rubric_v0'
    content_hash   TEXT NOT NULL,
    body           TEXT NOT NULL,      -- JSON: the rubric as registered
    source_path    TEXT,
    registered_at  TEXT NOT NULL
);

DELETE FROM scores WHERE rowid NOT IN (
    SELECT MAX(rowid) FROM scores GROUP BY run_id, scorer
);
CREATE UNIQUE INDEX scores_run_scorer ON scores(run_id, scorer);
