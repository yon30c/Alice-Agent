"""Sequential orchestration with fresh contexts and bounded task retries."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Protocol

from .core import Artifact, SQLiteStore, Task, TaskStatus


@dataclass(frozen=True)
class WorkerContext:
    """Only explicitly selected durable inputs enter a worker invocation."""

    objective_id: str
    task: Task
    input_results: tuple[tuple[str, str], ...]
    input_artifacts: tuple[Artifact, ...]
    child_results: tuple[tuple[str, str], ...] = ()
    child_artifacts: tuple[Artifact, ...] = ()
    previous_failures: tuple[str, ...] = ()
    conversation: tuple[object, ...] = ()
    attempt_id: str | None = None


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


class Decomposer(Protocol):
    def decompose(self, task: Task) -> tuple[Task, ...] | None:
        """Return child tasks, or None when the task should execute directly."""
        ...


class SequentialRunner:
    """Runs dependency-ready work sequentially with durable bounded retries."""

    def __init__(
        self,
        store: SQLiteStore,
        worker: Worker,
        verifier: Verifier,
        decomposer: Decomposer | None = None,
        *,
        max_depth: int = 4,
        max_tasks: int = 100,
        max_attempts: int = 2,
        max_planning_attempts: int | None = None,
        retry_backoff_seconds: float = 0.0,
    ):
        planning_limit = max_attempts if max_planning_attempts is None else max_planning_attempts
        if (max_depth < 0 or max_tasks < 1 or max_attempts < 1
                or planning_limit < 1 or retry_backoff_seconds < 0):
            raise ValueError("Limits must be positive (depth and backoff may be zero)")
        self.store = store
        self.worker = worker
        self.verifier = verifier
        self.decomposer = decomposer
        self.max_depth = max_depth
        self.max_tasks = max_tasks
        self.max_attempts = max_attempts
        self.max_planning_attempts = planning_limit
        self.retry_backoff_seconds = retry_backoff_seconds

    def _depth(self, task: Task, tasks: list[Task]) -> int:
        by_id = {item.id: item for item in tasks}
        depth = 0
        parent_id = task.parent_id
        while parent_id is not None:
            depth += 1
            parent = by_id.get(parent_id)
            if parent is None:
                raise ValueError(f"Unknown parent task: {parent_id}")
            parent_id = parent.parent_id
        return depth

    def _execute_with_retries(
        self,
        objective_id: str,
        task: Task,
        assembling_parent: bool,
    ) -> bool:
        attempts = self.store.get_attempts(task.id)
        if len(attempts) >= self.max_attempts:
            self.store.set_task_status(task.id, TaskStatus.FAILED)
            return False

        selected_results = tuple(
            (dependency_id, result)
            for dependency_id in task.dependencies
            if (result := self.store.get_result(dependency_id)) is not None
        )
        selected_artifacts = tuple(
            artifact
            for dependency_id in task.dependencies
            for artifact in self.store.get_artifacts(dependency_id)
        )

        child_results: tuple[tuple[str, str], ...] = ()
        child_artifacts: tuple[Artifact, ...] = ()
        if assembling_parent:
            children = self.store.get_children(task.id)
            child_results = tuple(
                (child.id, result)
                for child in children
                if (result := self.store.get_result(child.id)) is not None
            )
            child_artifacts = tuple(
                artifact
                for child in children
                for artifact in self.store.get_artifacts(child.id)
            )

        while len(attempts) < self.max_attempts:
            attempt = self.store.start_attempt(task.id)
            previous_failures = tuple(
                f"Attempt {item.number} ({item.error_category}): "
                f"{item.error_message or 'unspecified failure'}"
                for item in attempts if item.status == "failed"
            )
            context = WorkerContext(
                objective_id=objective_id,
                task=task,
                input_results=selected_results,
                input_artifacts=selected_artifacts,
                child_results=child_results,
                child_artifacts=child_artifacts,
                previous_failures=previous_failures,
                attempt_id=attempt.id,
            )

            try:
                output = self.worker.execute(context)
                if not isinstance(output, TaskOutput):
                    raise TypeError("Worker must return TaskOutput")
                if any(item.task_id != task.id for item in output.artifacts):
                    raise ValueError(
                        "Worker artifacts must belong to the executing task"
                    )

                self.store.save_result(task.id, output.result, output.artifacts)
                self.store.set_task_status(task.id, TaskStatus.VERIFYING)
                verification = self.verifier.verify(task, output)
                if not isinstance(verification, Verification):
                    raise TypeError("Verifier must return Verification")

                if verification.accepted:
                    self.store.finish_attempt(
                        attempt.id,
                        output=output.result,
                        next_task_status=TaskStatus.COMPLETED,
                    )
                    return True

                error_category = "verification"
                error_message = verification.reason or "Acceptance criteria not met"
            except Exception as exc:
                error_category = type(exc).__name__
                error_message = str(exc).strip() or type(exc).__name__
                output = None

            # Once a tool has been invoked, a failed/unverified attempt may
            # have changed the outside world. Never replay it automatically.
            has_tool_activity = bool(
                self.store.get_tool_invocations_for_attempt(attempt.id)
            )
            attempts_remaining = (
                len(attempts) + 1 < self.max_attempts and not has_tool_activity
            )
            next_status = (
                TaskStatus.PENDING if attempts_remaining
                else TaskStatus.BLOCKED if has_tool_activity
                else TaskStatus.FAILED
            )
            self.store.finish_attempt(
                attempt.id,
                output=output.result if output is not None else None,
                error_category=error_category,
                error_message=error_message[:1000],
                next_task_status=next_status,
            )
            attempts = self.store.get_attempts(task.id)
            if not attempts_remaining:
                return False
            self.store.set_task_status(task.id, TaskStatus.RUNNING)

        return False

    def _decompose_with_retries(self, task: Task) -> tuple[Task, ...] | None:
        """Retry planner calls with fresh requests and durable failure feedback."""
        failures: list[str] = []
        for number in range(1, self.max_planning_attempts + 1):
            self.store.record_task_event(
                task.id, "planning_attempt_started", {"attempt": number}
            )
            try:
                feedback_method = getattr(self.decomposer, "decompose_with_feedback", None)
                if callable(feedback_method):
                    children = feedback_method(task, tuple(failures))
                else:
                    children = self.decomposer.decompose(task)
                self.store.record_task_event(
                    task.id, "planning_attempt_succeeded",
                    {"attempt": number, "child_count": len(children or ())},
                )
                return children
            except Exception as exc:
                category = type(exc).__name__
                message = str(exc).strip() or category
                failure = f"Attempt {number} ({category}): {message[:500]}"
                failures.append(failure)
                self.store.record_task_event(
                    task.id, "planning_attempt_failed",
                    {"attempt": number, "error_category": category,
                     "error_message": message[:1000]},
                )
                if number < self.max_planning_attempts and self.retry_backoff_seconds:
                    time.sleep(min(30.0, self.retry_backoff_seconds * (2 ** (number - 1))))
        raise RuntimeError(
            f"Planner exhausted {self.max_planning_attempts} attempts: {failures[-1]}"
        )

    def run_ready(self, objective_id: str, max_tasks: int | None = None) -> int:
        self.store.recover_incomplete_tasks(objective_id)
        completed = 0

        while max_tasks is None or completed < max_tasks:
            tasks = self.store.get_tasks(objective_id)
            statuses = self.store.get_task_statuses(objective_id)
            selected: tuple[Task, bool] | None = None

            # A decomposed parent becomes runnable only after every child passes.
            for task in tasks:
                if statuses[task.id] != TaskStatus.NEEDS_DECOMPOSITION:
                    continue
                children = self.store.get_children(task.id)
                if children and all(
                    statuses[child.id] == TaskStatus.COMPLETED for child in children
                ):
                    selected = (task, True)
                    break

            # Otherwise choose the next dependency-ready leaf task.
            if selected is None:
                for task in tasks:
                    if statuses[task.id] not in (TaskStatus.PENDING, TaskStatus.READY):
                        continue
                    if self.store.get_children(task.id):
                        continue
                    if all(
                        statuses.get(dep_id) == TaskStatus.COMPLETED
                        for dep_id in task.dependencies
                    ):
                        selected = (task, False)
                        break

            if selected is None:
                break

            task, assembling_parent = selected
            self.store.set_task_status(task.id, TaskStatus.RUNNING)

            if (
                not assembling_parent
                and self.decomposer is not None
                and self._depth(task, tasks) < self.max_depth
            ):
                try:
                    children = self._decompose_with_retries(task)
                except Exception:
                    self.store.set_task_status(task.id, TaskStatus.FAILED)
                    continue
                if children:
                    if len(tasks) + len(children) > self.max_tasks:
                        self.store.set_task_status(task.id, TaskStatus.FAILED)
                        raise ValueError("Objective task-count limit exceeded")
                    if any(child.parent_id != task.id for child in children):
                        self.store.set_task_status(task.id, TaskStatus.FAILED)
                        raise ValueError("Every decomposed task must name its parent")
                    self.store.add_tasks(objective_id, children)
                    continue

            if self._execute_with_retries(objective_id, task, assembling_parent):
                completed += 1
            else:
                # A failed task does not prevent independent ready work from running.
                continue

        return completed
