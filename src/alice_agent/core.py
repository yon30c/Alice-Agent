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
        """Return interrupted in-flight tasks to pending for fresh-context retry."""
        with self._connect() as db:
            rows = db.execute(
                """SELECT id FROM tasks
                WHERE objective_id = ? AND status IN (?, ?)""",
                (objective_id, TaskStatus.RUNNING.value, TaskStatus.VERIFYING.value),
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE tasks SET status = ? WHERE id = ?",
                    (TaskStatus.PENDING.value, row["id"]),
                )
                self._event(
                    db, objective_id, row["id"], "task_recovered",
                    {"status": TaskStatus.PENDING.value},
                )
        return len(rows)

    def set_task_status(self, task_id: str, status: TaskStatus) -> None:
        allowed = {
            TaskStatus.PENDING: {TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.CANCELLED},
            TaskStatus.READY: {TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.CANCELLED},
            TaskStatus.RUNNING: {
                TaskStatus.PENDING, TaskStatus.NEEDS_DECOMPOSITION,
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

    def _event(
        self, db: sqlite3.Connection, objective_id: str, task_id: str | None,
        event_type: str, payload: dict[str, object],
    ) -> None:
        db.execute(
            """INSERT INTO events (id, objective_id, task_id, event_type, payload)
            VALUES (?, ?, ?, ?, ?)""",
            (str(uuid4()), objective_id, task_id, event_type, json.dumps(payload)),
        )
