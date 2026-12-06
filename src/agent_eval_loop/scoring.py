"""Writing scores. One row per (run, scorer); scoring again replaces the row."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any

from .checks import load_run, run_checks
from .evalconfig import ChecksConfig
from .project import now

CHECK_PREFIX = "check:"


def save_score(conn: sqlite3.Connection, *, run_id: str, scorer: str, value: float | None,
               passed: bool | None, detail: Any = None, rubric_version: str | None = None) -> None:
    conn.execute(
        "INSERT INTO scores (id, run_id, scorer, rubric_version, value, passed, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(run_id, scorer) DO UPDATE SET rubric_version = excluded.rubric_version,"
        " value = excluded.value, passed = excluded.passed, detail = excluded.detail,"
        " created_at = excluded.created_at",
        (str(uuid.uuid4()), run_id, scorer, rubric_version, value,
         None if passed is None else int(passed),
         None if detail is None else json.dumps(detail, ensure_ascii=False), now()),
    )


def runs_to_score(conn: sqlite3.Connection, *, prefix: str, run_id: str | None = None,
                  rescore: bool = False) -> list[str]:
    """Finished runs. Without rescore, only those with no score from `prefix` yet."""
    sql = "SELECT id FROM runs r WHERE status != 'running'"
    args: list = []
    if run_id:
        sql += " AND id = ?"
        args.append(run_id)
    else:
        sql += " AND experiment_id IS NULL"  # suite-runner runs are scored by the runner
    if not rescore:
        sql += " AND NOT EXISTS (SELECT 1 FROM scores s WHERE s.run_id = r.id AND s.scorer LIKE ?)"
        args.append(prefix + "%")
    sql += " ORDER BY started_at"
    return [row[0] for row in conn.execute(sql, args)]


@dataclass
class CheckSummary:
    runs: int = 0
    passed_runs: int = 0
    failures: dict[str, int] | None = None


def score_checks(conn: sqlite3.Connection, config: ChecksConfig, run_ids: list[str]) -> CheckSummary:
    summary = CheckSummary(failures={})
    with conn:
        for run_id in run_ids:
            run = load_run(conn, run_id)
            results = run_checks(run, config.policy_for(run.capability))
            # A check that no longer applies (policy changed) must not linger.
            conn.execute("DELETE FROM scores WHERE run_id = ? AND scorer LIKE ?",
                         (run_id, CHECK_PREFIX + "%"))
            for r in results:
                save_score(conn, run_id=run_id, scorer=CHECK_PREFIX + r.name,
                           value=1.0 if r.passed else 0.0, passed=r.passed,
                           detail={"reason": r.reason, "config_hash": config.hash})
                if not r.passed:
                    summary.failures[r.name] = summary.failures.get(r.name, 0) + 1
            summary.runs += 1
            summary.passed_runs += all(r.passed for r in results)
    return summary
