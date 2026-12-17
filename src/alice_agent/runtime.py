"""Sequential orchestration with a fresh, explicit context per task."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .core import Artifact, SQLiteStore, Task, TaskStatus


@dataclass(frozen=True)
class WorkerContext:
    """Only explicitly selected durable inputs enter a worker invocation."""

    objective_id: str
    task: Task
    input_results: tuple[tuple[str, str], ...]
    input_artifacts: tuple[Artifact, ...]
    conversation: tuple[object, ...] = ()


@dataclass(frozen=True)
class TaskOutput:
    result: str
    artifacts: tuple[Artifact, ...] = ()


@dataclass(frozen=True)
class Verification:
    accepted: bool
    reason: str = ""


class Worker(Protocol):
    def execute(self, context: WorkerContext) -> TaskOutput: ...


class Verifier(Protocol):
    def verify(self, task: Task, output: TaskOutput) -> Verification: ...


class SequentialRunner:
    """Runs dependency-ready tasks one at a time; SQLite remains authoritative."""

    def __init__(self, store: SQLiteStore, worker: Worker, verifier: Verifier):
        self.store = store
        self.worker = worker
        self.verifier = verifier

    def run_ready(self, objective_id: str, max_tasks: int | None = None) -> int:
        self.store.recover_incomplete_tasks(objective_id)
        tasks = self.store.get_tasks(objective_id)
        completed = 0

        while max_tasks is None or completed < max_tasks:
            statuses = self.store.get_task_statuses(objective_id)
            next_task = next(
                (
                    task for task in tasks
                    if statuses[task.id] in (TaskStatus.PENDING, TaskStatus.READY)
                    and all(
                        statuses.get(dep_id) == TaskStatus.COMPLETED
                        for dep_id in task.dependencies
                    )
                ),
                None,
            )
            if next_task is None:
                break

            self.store.set_task_status(next_task.id, TaskStatus.RUNNING)
            selected_results = tuple(
                (dependency_id, result)
                for dependency_id in next_task.dependencies
                if (result := self.store.get_result(dependency_id)) is not None
            )
            selected_artifacts = tuple(
                artifact
                for dependency_id in next_task.dependencies
                for artifact in self.store.get_artifacts(dependency_id)
            )
            context = WorkerContext(
                objective_id=objective_id,
                task=next_task,
                input_results=selected_results,
                input_artifacts=selected_artifacts,
            )
            output = self.worker.execute(context)
            if any(item.task_id != next_task.id for item in output.artifacts):
                self.store.set_task_status(next_task.id, TaskStatus.FAILED)
                raise ValueError("Worker artifacts must belong to the executing task")

            self.store.save_result(next_task.id, output.result, output.artifacts)
            self.store.set_task_status(next_task.id, TaskStatus.VERIFYING)
            verification = self.verifier.verify(next_task, output)
            if verification.accepted:
                self.store.set_task_status(next_task.id, TaskStatus.COMPLETED)
                completed += 1
            else:
                self.store.set_task_status(next_task.id, TaskStatus.FAILED)
                break

        return completed
