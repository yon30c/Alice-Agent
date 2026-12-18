"""Core records, graph validation, and SQLite persistence.

The database is the source of truth. Model conversations are deliberately
not represented here: an execution context is temporary by design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import json
from pathlib import Path
import sqlite3
from typing import Iterable
from uuid import uuid4


class TaskStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    NEEDS_DECOMPOSITION = "needs_decomposition"
    BLOCKED = "blocked"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class Objective:
    title: str
    description: str
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(frozen=True)
class Task:
    objective_id: str
    title: str
    description: str
    acceptance_criteria: tuple[str, ...]
    dependencies: tuple[str, ...] = ()
    parent_id: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(frozen=True)
class Artifact:
    task_id: str
    name: str
    content: str
    media_type: str = "text/plain"
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(frozen=True)
class ToolInvocation:
    id: str
    objective_id: str
    task_id: str
    attempt_id: str
    tool_name: str
    arguments: str
    status: str
    output: str | None
    error_category: str | None
    error_message: str | None
    started_at: str
    finished_at: str | None


@dataclass(frozen=True)
class ExecutionAttempt:
    id: str
    task_id: str
    number: int
    status: str
    output: str | None
    error_category: str | None
    error_message: str | None
    started_at: str
    finished_at: str | None


def validate_task_graph(tasks: Iterable[Task]) -> None:
    """Reject duplicate IDs, missing dependencies, self-links, and cycles."""
    items = list(tasks)
    by_id = {task.id: task for task in items}
    if len(by_id) != len(items):
        raise ValueError("Task IDs must be unique")

    for task in items:
        if task.id in task.dependencies:
            raise ValueError(f"Task {task.id} cannot depend on itself")
        missing = set(task.dependencies) - by_id.keys()
        if missing:
            raise ValueError(
                f"Task {task.id} has unknown dependencies: {sorted(missing)}"
            )
        if task.parent_id is not None and task.parent_id not in by_id:
            raise ValueError(f"Task {task.id} has unknown parent {task.parent_id}")

    parent_visiting: set[str] = set()
    parent_visited: set[str] = set()

    def visit_parent(task_id: str) -> None:
        if task_id in parent_visiting:
            raise ValueError("Task hierarchy contains a parent cycle")
        if task_id in parent_visited:
            return
        parent_visiting.add(task_id)
        parent_id = by_id[task_id].parent_id
        if parent_id is not None:
            visit_parent(parent_id)
        parent_visiting.remove(task_id)
        parent_visited.add(task_id)

    for task_id in by_id:
        visit_parent(task_id)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise ValueError("Task graph contains a dependency cycle")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency_id in by_id[task_id].dependencies:
            visit(dependency_id)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in by_id:
        visit(task_id)


class SQLiteStore:
    """Small durable store for objectives, tasks, artifacts, and events."""

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS objectives (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    objective_id TEXT NOT NULL REFERENCES objectives(id),
                    parent_id TEXT REFERENCES tasks(id) DEFERRABLE INITIALLY DEFERRED,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    acceptance_criteria TEXT NOT NULL,
                    dependencies TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id),
                    name TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS execution_attempts (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id),
                    number INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    output TEXT,
                    error_category TEXT,
                    error_message TEXT,
                    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TEXT,
                    UNIQUE(task_id, number)
                );
                CREATE TABLE IF NOT EXISTS tool_invocations (
                    id TEXT PRIMARY KEY,
                    objective_id TEXT NOT NULL REFERENCES objectives(id),
                    task_id TEXT NOT NULL REFERENCES tasks(id),
                    attempt_id TEXT NOT NULL REFERENCES execution_attempts(id),
                    tool_name TEXT NOT NULL,
                    arguments TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output TEXT,
                    error_category TEXT,
                    error_message TEXT,
                    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS tool_invocations_attempt_idx
                    ON tool_invocations(attempt_id);
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    objective_id TEXT NOT NULL REFERENCES objectives(id),
                    task_id TEXT,
                    event_type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    def create_objective(self, objective: Objective, tasks: Iterable[Task]) -> None:
        task_list = list(tasks)
        if any(task.objective_id != objective.id for task in task_list):
            raise ValueError("Every task must belong to the supplied objective")
        validate_task_graph(task_list)

        with self._connect() as db:
            db.execute(
                "INSERT INTO objectives (id, title, description) VALUES (?, ?, ?)",
                (objective.id, objective.title, objective.description),
            )
            for task in task_list:
                db.execute(
                    """INSERT INTO tasks
                    (id, objective_id, parent_id, title, description,
                     acceptance_criteria, dependencies)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task.id, task.objective_id, task.parent_id, task.title,
                        task.description, json.dumps(task.acceptance_criteria),
                        json.dumps(task.dependencies),
                    ),
                )
            self._event(db, objective.id, None, "objective_created",
                        {"task_count": len(task_list)})


    def list_objectives(self) -> list[dict[str, object]]:
        """Return objective summaries with status derived from their task states."""
        with self._connect() as db:
            objectives = db.execute(
                """SELECT id, title, description, created_at
                FROM objectives ORDER BY created_at DESC, rowid DESC"""
            ).fetchall()
            summaries = []
            for objective in objectives:
                rows = db.execute(
                    "SELECT status FROM tasks WHERE objective_id = ?",
                    (objective["id"],),
                ).fetchall()
                counts: dict[str, int] = {}
                for row in rows:
                    counts[row["status"]] = counts.get(row["status"], 0) + 1
                if not rows:
                    status = "empty"
                elif counts.get("blocked"):
                    status = "blocked"
                elif counts.get("failed"):
                    status = "failed"
                elif counts.get("running") or counts.get("verifying"):
                    status = "running"
                elif all(row["status"] == TaskStatus.COMPLETED.value for row in rows):
                    status = "completed"
                elif counts.get("cancelled") == len(rows):
                    status = "cancelled"
                else:
                    status = "pending"
                summaries.append({
                    "id": objective["id"],
                    "title": objective["title"],
                    "description": objective["description"],
                    "created_at": objective["created_at"],
                    "status": status,
                    "task_count": len(rows),
                    "task_statuses": counts,
                })
        return summaries

    def get_events(
        self, objective_id: str, task_id: str | None = None
    ) -> list[dict[str, object]]:
        """Return persisted lifecycle events in creation order."""
        with self._connect() as db:
            exists = db.execute(
                "SELECT 1 FROM objectives WHERE id = ?", (objective_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(objective_id)
            if task_id is None:
                rows = db.execute(
                    """SELECT id, task_id, event_type, payload, created_at
                    FROM events WHERE objective_id = ? ORDER BY rowid""",
                    (objective_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT id, task_id, event_type, payload, created_at
                    FROM events WHERE objective_id = ? AND task_id = ?
                    ORDER BY rowid""",
                    (objective_id, task_id),
                ).fetchall()
        return [
            {
                "id": row["id"],
                "task_id": row["task_id"],
                "event_type": row["event_type"],
                "payload": json.loads(row["payload"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_tasks(self, objective_id: str) -> list[Task]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM tasks WHERE objective_id = ? ORDER BY rowid",
                (objective_id,),
            ).fetchall()
        return [
            Task(
                id=row["id"],
                objective_id=row["objective_id"],
                parent_id=row["parent_id"],
                title=row["title"],
                description=row["description"],
                acceptance_criteria=tuple(json.loads(row["acceptance_criteria"])),
                dependencies=tuple(json.loads(row["dependencies"])),
            )
            for row in rows
        ]

    def add_tasks(self, objective_id: str, tasks: Iterable[Task]) -> None:
        """Atomically append tasks after validating the complete objective graph."""
        additions = list(tasks)
        if not additions:
            raise ValueError("At least one child task is required")
        if any(task.objective_id != objective_id for task in additions):
            raise ValueError("Every added task must belong to the objective")
        parent_ids = {task.parent_id for task in additions}
        if len(parent_ids) != 1 or None in parent_ids:
            raise ValueError("Added tasks must share one existing parent")
        parent_id = next(iter(parent_ids))

        with self._connect() as db:
            objective = db.execute(
                "SELECT id FROM objectives WHERE id = ?", (objective_id,)
            ).fetchone()
            if objective is None:
                raise KeyError(objective_id)
            existing_rows = db.execute(
                "SELECT * FROM tasks WHERE objective_id = ?", (objective_id,)
            ).fetchall()
            existing = [
                Task(
                    id=row["id"], objective_id=row["objective_id"],
                    parent_id=row["parent_id"], title=row["title"],
                    description=row["description"],
                    acceptance_criteria=tuple(json.loads(row["acceptance_criteria"])),
                    dependencies=tuple(json.loads(row["dependencies"])),
                )
                for row in existing_rows
            ]
            validate_task_graph(existing + additions)
            parent = next((task for task in existing if task.id == parent_id), None)
            if parent is None:
                raise ValueError(f"Unknown parent task: {parent_id}")
            parent_status = db.execute(
                "SELECT status FROM tasks WHERE id = ?", (parent_id,)
            ).fetchone()["status"]
            if parent_status != TaskStatus.RUNNING.value:
                raise ValueError("Only a running task can be decomposed")
            for task in additions:
                db.execute(
                    """INSERT INTO tasks
                    (id, objective_id, parent_id, title, description,
                     acceptance_criteria, dependencies)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task.id, task.objective_id, task.parent_id, task.title,
                        task.description, json.dumps(task.acceptance_criteria),
                        json.dumps(task.dependencies),
                    ),
                )
            db.execute(
                "UPDATE tasks SET status = ? WHERE id = ?",
                (TaskStatus.NEEDS_DECOMPOSITION.value, parent_id),
            )
            self._event(
                db, objective_id, parent_id, "tasks_decomposed",
                {"task_ids": [task.id for task in additions]},
            )

    def get_children(self, parent_id: str) -> list[Task]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM tasks WHERE parent_id = ? ORDER BY rowid",
                (parent_id,),
            ).fetchall()
        return [
            Task(
                id=row["id"], objective_id=row["objective_id"],
                parent_id=row["parent_id"], title=row["title"],
                description=row["description"],
                acceptance_criteria=tuple(json.loads(row["acceptance_criteria"])),
                dependencies=tuple(json.loads(row["dependencies"])),
            )
            for row in rows
        ]

    def get_task_statuses(self, objective_id: str) -> dict[str, TaskStatus]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, status FROM tasks WHERE objective_id = ?",
                (objective_id,),
            ).fetchall()
        return {row["id"]: TaskStatus(row["status"]) for row in rows}

    def recover_incomplete_tasks(self, objective_id: str) -> int:
        """Reconcile interrupted tasks; block any task with tool activity for review."""
        with self._connect() as db:
            rows = db.execute(
                """SELECT id FROM tasks
                WHERE objective_id = ? AND status IN (?, ?)""",
                (objective_id, TaskStatus.RUNNING.value, TaskStatus.VERIFYING.value),
            ).fetchall()
            for row in rows:
                interrupted_attempts = db.execute(
                    "SELECT id FROM execution_attempts WHERE task_id = ? AND status = 'running'",
                    (row["id"],),
                ).fetchall()
                has_tool_activity = False
                for attempt_row in interrupted_attempts:
                    invocation_rows = db.execute(
                        "SELECT id, status FROM tool_invocations WHERE attempt_id = ?",
                        (attempt_row["id"],),
                    ).fetchall()
                    if invocation_rows:
                        has_tool_activity = True
                    for invocation in invocation_rows:
                        if invocation["status"] != "running":
                            continue
                        db.execute(
                            """UPDATE tool_invocations SET status = 'unknown',
                                error_category = 'interrupted',
                                error_message = 'Process stopped; external effect may have occurred',
                                finished_at = CURRENT_TIMESTAMP WHERE id = ?""",
                            (invocation["id"],),
                        )
                        self._event(
                            db, objective_id, row["id"], "tool_invocation_unknown",
                            {"invocation_id": invocation["id"], "reason": "interrupted"},
                        )
                db.execute(
                    """UPDATE execution_attempts
                    SET status = 'failed', error_category = 'interrupted',
                        error_message = 'Process stopped before the attempt finished',
                        finished_at = CURRENT_TIMESTAMP
                    WHERE task_id = ? AND status = 'running'""",
                    (row["id"],),
                )
                recovered_status = (
                    TaskStatus.BLOCKED if has_tool_activity else TaskStatus.PENDING
                )
                db.execute(
                    "UPDATE tasks SET status = ? WHERE id = ?",
                    (recovered_status.value, row["id"]),
                )
                self._event(
                    db, objective_id, row["id"], "task_recovered",
                    {"status": recovered_status.value,
                     "reason": "tool_activity_requires_reconciliation" if has_tool_activity else "interrupted"},
                )
        return len(rows)

    def start_attempt(self, task_id: str) -> ExecutionAttempt:
        """Persist a new attempt for a task already marked running."""
        with self._connect() as db:
            row = db.execute(
                "SELECT objective_id, status FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            if row["status"] != TaskStatus.RUNNING.value:
                raise ValueError("An attempt can start only for a running task")
            number = db.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 FROM execution_attempts WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]
            attempt_id = str(uuid4())
            db.execute(
                """INSERT INTO execution_attempts (id, task_id, number, status)
                VALUES (?, ?, ?, 'running')""",
                (attempt_id, task_id, number),
            )
            self._event(
                db, row["objective_id"], task_id, "attempt_started",
                {"attempt_id": attempt_id, "number": number},
            )
            result = db.execute(
                "SELECT * FROM execution_attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
        return self._attempt_from_row(result)

    def finish_attempt(
        self,
        attempt_id: str,
        *,
        output: str | None = None,
        error_category: str | None = None,
        error_message: str | None = None,
        next_task_status: TaskStatus | None = None,
    ) -> None:
        """Finish an attempt once, retaining its output or concise failure."""
        status = "succeeded" if error_category is None else "failed"
        with self._connect() as db:
            row = db.execute(
                """SELECT a.task_id, a.status, t.objective_id
                FROM execution_attempts a JOIN tasks t ON t.id = a.task_id
                WHERE a.id = ?""",
                (attempt_id,),
            ).fetchone()
            if row is None:
                raise KeyError(attempt_id)
            if row["status"] != "running":
                raise ValueError("Execution attempt is already finished")
            db.execute(
                """UPDATE execution_attempts
                SET status = ?, output = ?, error_category = ?, error_message = ?,
                    finished_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                (status, output, error_category, error_message, attempt_id),
            )
            self._event(
                db, row["objective_id"], row["task_id"], "attempt_finished",
                {"attempt_id": attempt_id, "status": status,
                 "error_category": error_category},
            )
            if next_task_status is not None:
                db.execute(
                    "UPDATE tasks SET status = ? WHERE id = ?",
                    (next_task_status.value, row["task_id"]),
                )
                self._event(
                    db, row["objective_id"], row["task_id"],
                    "task_status_changed", {"status": next_task_status.value},
                )

    def get_attempts(self, task_id: str) -> list[ExecutionAttempt]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM execution_attempts WHERE task_id = ? ORDER BY number",
                (task_id,),
            ).fetchall()
        return [self._attempt_from_row(row) for row in rows]

    @staticmethod
    def _attempt_from_row(row: sqlite3.Row) -> ExecutionAttempt:
        return ExecutionAttempt(
            id=row["id"], task_id=row["task_id"], number=row["number"],
            status=row["status"], output=row["output"],
            error_category=row["error_category"],
            error_message=row["error_message"],
            started_at=row["started_at"], finished_at=row["finished_at"],
        )

    def set_task_status(self, task_id: str, status: TaskStatus) -> None:
        allowed = {
            TaskStatus.PENDING: {TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.CANCELLED},
            TaskStatus.READY: {TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.CANCELLED},
            TaskStatus.RUNNING: {
                TaskStatus.PENDING, TaskStatus.BLOCKED, TaskStatus.NEEDS_DECOMPOSITION,
                TaskStatus.VERIFYING, TaskStatus.FAILED,
            },
            TaskStatus.VERIFYING: {
                TaskStatus.PENDING, TaskStatus.COMPLETED, TaskStatus.FAILED,
            },
            TaskStatus.NEEDS_DECOMPOSITION: {
                TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.FAILED,
                TaskStatus.CANCELLED,
            },
            TaskStatus.BLOCKED: {TaskStatus.PENDING, TaskStatus.CANCELLED},
            TaskStatus.FAILED: {TaskStatus.PENDING, TaskStatus.CANCELLED},
            TaskStatus.COMPLETED: set(),
            TaskStatus.CANCELLED: set(),
        }
        with self._connect() as db:
            row = db.execute(
                "SELECT objective_id FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            current_row = db.execute(
                "SELECT status FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            current = TaskStatus(current_row["status"])
            if status != current and status not in allowed[current]:
                raise ValueError(f"Invalid task transition: {current} -> {status}")
            db.execute("UPDATE tasks SET status = ? WHERE id = ?",
                       (status.value, task_id))
            self._event(db, row["objective_id"], task_id, "task_status_changed",
                        {"status": status.value})

    def save_result(
        self, task_id: str, result: str, artifacts: Iterable[Artifact] = ()
    ) -> None:
        artifact_list = list(artifacts)
        with self._connect() as db:
            row = db.execute(
                "SELECT objective_id FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            if any(item.task_id != task_id for item in artifact_list):
                raise ValueError("Artifact task_id must match the result task")
            db.execute("UPDATE tasks SET result = ? WHERE id = ?",
                       (result, task_id))
            # A recovered attempt replaces the previous attempt's outputs.
            db.execute("DELETE FROM artifacts WHERE task_id = ?", (task_id,))
            for item in artifact_list:
                db.execute(
                    """INSERT INTO artifacts
                    (id, task_id, name, media_type, content)
                    VALUES (?, ?, ?, ?, ?)""",
                    (item.id, item.task_id, item.name, item.media_type, item.content),
                )
            self._event(db, row["objective_id"], task_id, "task_result_saved",
                        {"artifact_count": len(artifact_list)})

    def get_result(self, task_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT result FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        if row is None:
            raise KeyError(task_id)
        return row["result"]

    def get_artifacts(self, task_id: str) -> list[Artifact]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM artifacts WHERE task_id = ? ORDER BY rowid",
                (task_id,),
            ).fetchall()
        return [
            Artifact(
                id=row["id"], task_id=row["task_id"], name=row["name"],
                media_type=row["media_type"], content=row["content"],
            )
            for row in rows
        ]

    def start_tool_invocation(
        self, objective_id: str, task_id: str, attempt_id: str,
        tool_name: str, arguments: dict[str, object],
    ) -> ToolInvocation:
        """Journal an approved tool action before its handler can run."""
        encoded_arguments = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        with self._connect() as db:
            row = db.execute(
                """SELECT t.objective_id, t.status, a.status AS attempt_status,
                          a.task_id AS attempt_task
                FROM tasks t JOIN execution_attempts a ON a.task_id = t.id
                WHERE t.id = ? AND a.id = ?""",
                (task_id, attempt_id),
            ).fetchone()
            if row is None:
                raise KeyError(attempt_id)
            if row["objective_id"] != objective_id or row["attempt_task"] != task_id:
                raise ValueError("Tool invocation context does not match its task")
            if row["status"] != TaskStatus.RUNNING.value or row["attempt_status"] != "running":
                raise ValueError("Tool invocation requires a running task attempt")
            invocation_id = str(uuid4())
            db.execute(
                """INSERT INTO tool_invocations
                (id, objective_id, task_id, attempt_id, tool_name, arguments, status)
                VALUES (?, ?, ?, ?, ?, ?, 'running')""",
                (invocation_id, objective_id, task_id, attempt_id, tool_name, encoded_arguments),
            )
            self._event(
                db, objective_id, task_id, "tool_invocation_started",
                {"invocation_id": invocation_id, "attempt_id": attempt_id,
                 "tool_name": tool_name},
            )
            row = db.execute(
                "SELECT * FROM tool_invocations WHERE id = ?", (invocation_id,)
            ).fetchone()
        return self._tool_invocation_from_row(row)

    def finish_tool_invocation(
        self, invocation_id: str, *, status: str, output: object = None,
        error_category: str | None = None, error_message: str | None = None,
    ) -> None:
        if status not in {"succeeded", "failed", "unknown"}:
            raise ValueError("Invalid tool invocation status")
        encoded_output = None if output is None else json.dumps(
            output, ensure_ascii=False, allow_nan=False
        )
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM tool_invocations WHERE id = ?", (invocation_id,)
            ).fetchone()
            if row is None:
                raise KeyError(invocation_id)
            if row["status"] != "running":
                raise ValueError("Tool invocation is already finished")
            db.execute(
                """UPDATE tool_invocations SET status = ?, output = ?,
                    error_category = ?, error_message = ?, finished_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                (status, encoded_output, error_category, error_message, invocation_id),
            )
            self._event(
                db, row["objective_id"], row["task_id"], "tool_invocation_finished",
                {"invocation_id": invocation_id, "status": status,
                 "tool_name": row["tool_name"], "error_category": error_category},
            )

    def reconcile_tool_invocation(
        self, invocation_id: str, *, outcome: str, note: str | None = None,
        output: object = None,
    ) -> None:
        """Resolve an unknown action using an externally verified outcome."""
        if outcome not in {"succeeded", "failed"}:
            raise ValueError("Reconciliation outcome must be succeeded or failed")
        if not isinstance(note, str) or not note.strip():
            raise ValueError("A reconciliation note is required")
        if outcome == "failed" and output is not None:
            raise ValueError("A failed action cannot have a success output")
        encoded_output = None if output is None else json.dumps(
            output, ensure_ascii=False, allow_nan=False
        )
        with self._connect() as db:
            row = db.execute(
                """SELECT i.*, t.status AS task_status
                FROM tool_invocations i JOIN tasks t ON t.id = i.task_id
                WHERE i.id = ?""",
                (invocation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(invocation_id)
            if row["task_status"] != TaskStatus.BLOCKED.value:
                raise ValueError("Tool actions can be reconciled only while the task is blocked")
            if row["status"] != "unknown":
                raise ValueError("Only unknown tool invocations can be reconciled")
            db.execute(
                """UPDATE tool_invocations SET status = ?, output = ?,
                    error_category = NULL, error_message = ?, finished_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                (outcome, encoded_output, note.strip()[:1000], invocation_id),
            )
            self._event(
                db, row["objective_id"], row["task_id"], "tool_invocation_reconciled",
                {"invocation_id": invocation_id, "outcome": outcome,
                 "note": note.strip()[:500]},
            )

    def resume_blocked_task(self, task_id: str) -> None:
        """Explicitly return a reconciled blocked task to pending."""
        with self._connect() as db:
            row = db.execute(
                "SELECT objective_id, status FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            if row["status"] != TaskStatus.BLOCKED.value:
                raise ValueError("Only blocked tasks can be resumed")
            invocations = db.execute(
                "SELECT status FROM tool_invocations WHERE task_id = ?", (task_id,)
            ).fetchall()
            if not invocations:
                raise ValueError("Blocked task has no journaled tool activity to reconcile")
            if any(item["status"] in {"unknown", "running"} for item in invocations):
                raise ValueError("All tool invocations must be reconciled before resuming")
            db.execute(
                "UPDATE tasks SET status = ? WHERE id = ?",
                (TaskStatus.PENDING.value, task_id),
            )
            self._event(
                db, row["objective_id"], task_id, "blocked_task_resumed",
                {"status": TaskStatus.PENDING.value,
                 "reconciled_invocation_count": len(invocations)},
            )

    def find_reusable_tool_invocation(
        self, task_id: str, tool_name: str, arguments: dict[str, object]
    ) -> ToolInvocation | None:
        """Find a confirmed successful identical write to prevent replay."""
        encoded_arguments = json.dumps(
            arguments, ensure_ascii=False, allow_nan=False, sort_keys=True
        )
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM tool_invocations
                WHERE task_id = ? AND tool_name = ? AND status = 'succeeded'
                ORDER BY rowid DESC""",
                (task_id, tool_name),
            ).fetchall()
        for row in rows:
            if json.dumps(
                json.loads(row["arguments"]), ensure_ascii=False,
                allow_nan=False, sort_keys=True
            ) == encoded_arguments:
                return self._tool_invocation_from_row(row)
        return None

    def get_tool_invocations_for_attempt(
        self, attempt_id: str
    ) -> list[ToolInvocation]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM tool_invocations WHERE attempt_id = ? ORDER BY started_at, rowid",
                (attempt_id,),
            ).fetchall()
        return [self._tool_invocation_from_row(row) for row in rows]

    def get_tool_invocations(self, task_id: str) -> list[ToolInvocation]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM tool_invocations WHERE task_id = ? ORDER BY started_at, rowid",
                (task_id,),
            ).fetchall()
        return [self._tool_invocation_from_row(row) for row in rows]

    @staticmethod
    def _tool_invocation_from_row(row: sqlite3.Row) -> ToolInvocation:
        return ToolInvocation(
            id=row["id"], objective_id=row["objective_id"], task_id=row["task_id"],
            attempt_id=row["attempt_id"], tool_name=row["tool_name"],
            arguments=row["arguments"], status=row["status"], output=row["output"],
            error_category=row["error_category"], error_message=row["error_message"],
            started_at=row["started_at"], finished_at=row["finished_at"],
        )

    def record_task_event(
        self, task_id: str, event_type: str, payload: dict[str, object]
    ) -> None:
        """Persist a task-scoped lifecycle event."""
        with self._connect() as db:
            row = db.execute(
                "SELECT objective_id FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            self._event(db, row["objective_id"], task_id, event_type, payload)

    def _event(
        self, db: sqlite3.Connection, objective_id: str, task_id: str | None,
        event_type: str, payload: dict[str, object],
    ) -> None:
        db.execute(
            """INSERT INTO events (id, objective_id, task_id, event_type, payload)
            VALUES (?, ?, ?, ?, ?)""",
            (str(uuid4()), objective_id, task_id, event_type, json.dumps(payload)),
        )
