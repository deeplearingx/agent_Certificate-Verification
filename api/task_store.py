"""Small persistent index for uploaded verification tasks.

The PDF and Markdown report remain files; SQLite stores their metadata and the
report text so completed records survive an API restart.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Lock
from typing import Any


_LOCK = Lock()
_FIELDS = (
    "task_id", "status", "filename", "pdf_path", "report_path", "report",
    "created_at", "updated_at", "progress", "current_step", "logs",
    "warnings", "errors", "checks", "finished_at", "review_status", "review_note", "reviewed_at",
)


def _connect(root: Path) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "tasks.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
        task_id TEXT PRIMARY KEY, status TEXT NOT NULL, filename TEXT NOT NULL,
        pdf_path TEXT NOT NULL, report_path TEXT, report TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, progress INTEGER NOT NULL,
        current_step TEXT, logs TEXT NOT NULL, warnings TEXT NOT NULL,
        errors TEXT NOT NULL, checks TEXT NOT NULL DEFAULT '{}', finished_at TEXT,
        review_status TEXT, review_note TEXT, reviewed_at TEXT
    )""")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
    if "checks" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN checks TEXT NOT NULL DEFAULT '{}'")
    if "finished_at" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN finished_at TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS review_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
        status TEXT NOT NULL, note TEXT NOT NULL, reviewer TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    return conn


def save(root: Path, task: dict[str, Any]) -> None:
    values = [json.dumps(task.get(key, {} if key == "checks" else []), ensure_ascii=False) if key in {"logs", "warnings", "errors", "checks"} else task.get(key) for key in _FIELDS]
    columns = ", ".join(_FIELDS)
    placeholders = ", ".join("?" for _ in _FIELDS)
    updates = ", ".join(f"{key}=excluded.{key}" for key in _FIELDS if key != "task_id")
    with _LOCK, closing(_connect(root)) as conn:
        with conn:
            conn.execute(f"INSERT INTO tasks ({columns}) VALUES ({placeholders}) ON CONFLICT(task_id) DO UPDATE SET {updates}", values)


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    value = dict(row)
    for key in ("logs", "warnings", "errors"):
        value[key] = json.loads(value[key] or "[]")
    value["checks"] = json.loads(value["checks"] or "{}")
    return value


def get(root: Path, task_id: str) -> dict[str, Any] | None:
    with _LOCK, closing(_connect(root)) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _decode(row) if row else None


def list_tasks(root: Path, *, limit: int = 100, offset: int = 0, search: str = "", statuses: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], int]:
    conditions: list[str] = []
    params: list[Any] = []
    if search:
        conditions.append("(filename LIKE ? OR task_id LIKE ?)")
        params.extend((f"%{search}%", f"%{search}%"))
    if statuses:
        conditions.append(f"status IN ({', '.join('?' for _ in statuses)})")
        params.extend(statuses)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    with _LOCK, closing(_connect(root)) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM tasks {where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM tasks {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_decode(row) for row in rows], total


def status_counts(root: Path) -> dict[str, int]:
    with _LOCK, closing(_connect(root)) as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS count FROM tasks GROUP BY status").fetchall()
    return {row["status"]: row["count"] for row in rows}


def analytics_rows(root: Path) -> list[dict[str, Any]]:
    with _LOCK, closing(_connect(root)) as conn:
        rows = conn.execute(
            """SELECT task_id, status, filename, created_at, updated_at, finished_at,
                      checks, substr(report, 1, 120) AS report_intro
               FROM tasks ORDER BY created_at DESC"""
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["checks"] = json.loads(item["checks"] or "{}")
        result.append(item)
    return result


def add_review(root: Path, *, task_id: str, status: str, note: str, reviewer: str, created_at: str) -> None:
    with _LOCK, closing(_connect(root)) as conn:
        with conn:
            conn.execute(
                "INSERT INTO review_events (task_id, status, note, reviewer, created_at) VALUES (?, ?, ?, ?, ?)",
                (task_id, status, note, reviewer, created_at),
            )


def list_reviews(root: Path, task_id: str) -> list[dict[str, Any]]:
    with _LOCK, closing(_connect(root)) as conn:
        rows = conn.execute(
            "SELECT status, note, reviewer, created_at FROM review_events WHERE task_id = ? ORDER BY id DESC",
            (task_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_interrupted(root: Path, active_ids: set[str]) -> None:
    """Mark jobs abandoned by a previous API process as failed."""
    with _LOCK, closing(_connect(root)) as conn:
        with conn:
            rows = conn.execute(
                "SELECT task_id, errors FROM tasks WHERE status IN ('pending', 'running', 'cancelling')"
            ).fetchall()
            for row in rows:
                if row["task_id"] in active_ids:
                    continue
                errors = json.loads(row["errors"] or "[]")
                errors.append("API 服务重启，任务已中断；请重新提交。")
                conn.execute(
                    "UPDATE tasks SET status = 'failed', current_step = 'interrupted', errors = ? WHERE task_id = ?",
                    (json.dumps(errors, ensure_ascii=False), row["task_id"]),
                )
