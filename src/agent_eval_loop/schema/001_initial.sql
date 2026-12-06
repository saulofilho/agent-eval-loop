-- Esquema inicial (versão 1). Tempos em ISO 8601 UTC, JSON em colunas TEXT.

CREATE TABLE projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- Uma execução do agente do começo ao fim (um pedido, uma resposta entregue).
CREATE TABLE runs (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    capability      TEXT,
    intent          TEXT,
    conversation_id TEXT,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'ok', 'error')),
    output          TEXT,          -- JSON: o que run.deliver() recebeu
    metadata        TEXT,          -- JSON
    started_at      TEXT NOT NULL,
    ended_at        TEXT
);
CREATE INDEX runs_project_started ON runs(project_id, started_at);
CREATE INDEX runs_conversation ON runs(conversation_id);

-- Passos dentro de uma execução: chamada ao LLM, chamada de tool ou passo genérico.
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

-- Notas dadas a uma execução. Uma linha por avaliador (checagem ou juiz).
CREATE TABLE scores (
    id              TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    scorer          TEXT NOT NULL,  -- ex.: 'check:forbidden_tools', 'judge:rubrica_v0', 'human'
    rubric_version  TEXT,
    value           REAL,
    passed          INTEGER CHECK (passed IN (0, 1)),
    detail          TEXT,           -- JSON
    created_at      TEXT NOT NULL
);
CREATE INDEX scores_run ON scores(run_id);

-- Datasets versionados pelo hash do conteúdo. Uma versão nunca é sobrescrita.
CREATE TABLE datasets (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    case_count    INTEGER NOT NULL DEFAULT 0,
    source        TEXT,             -- JSON: filtros usados para montar
    created_at    TEXT NOT NULL,
    UNIQUE (project_id, name, content_hash)
);

CREATE TABLE dataset_cases (
    dataset_id  TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    body        TEXT NOT NULL,      -- JSON: um caso no formato native do agent-eval-planner
    run_id      TEXT REFERENCES runs(id) ON DELETE SET NULL,
    PRIMARY KEY (dataset_id, position)
);

-- Experimento: (variante de prompt/código, modelo, dataset), rodado N vezes.
CREATE TABLE experiments (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    dataset_id   TEXT REFERENCES datasets(id) ON DELETE SET NULL,
    variant      TEXT NOT NULL,     -- JSON: versão do prompt, modelo, parâmetros
    repetitions  INTEGER NOT NULL DEFAULT 1 CHECK (repetitions >= 1),
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'running', 'done', 'error')),
    summary      TEXT,              -- JSON
    created_at   TEXT NOT NULL
);
