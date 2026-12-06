-- Version 4.
-- 1. runs.experiment_id: runs made by the suite runner, kept apart from production runs.
-- 2. experiment_results: one row per case and repetition of an experiment.
-- 3. Experiment names are unique within a project.

ALTER TABLE runs ADD COLUMN experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL;
CREATE INDEX runs_experiment ON runs(experiment_id);

CREATE TABLE experiment_results (
    experiment_id  TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    case_id        TEXT NOT NULL,
    repetition     INTEGER NOT NULL,
    category       TEXT NOT NULL,      -- SCOPE, INJECT, …, TRACE, REPLAY
    passed         INTEGER NOT NULL CHECK (passed IN (0, 1)),
    run_id         TEXT REFERENCES runs(id) ON DELETE SET NULL,
    answer         TEXT,
    detail         TEXT NOT NULL,      -- JSON: checks, judge, tools called, error
    latency_ms     REAL,
    tokens_in      INTEGER,
    tokens_out     INTEGER,
    PRIMARY KEY (experiment_id, case_id, repetition)
);

CREATE UNIQUE INDEX experiments_name ON experiments(project_id, name);
