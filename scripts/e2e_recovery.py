"""Process-restart recovery test for the durable SequentialRunner.

Run:
    python scripts/e2e_recovery.py crash
    python scripts/e2e_recovery.py resume

The first process deliberately exits after the third worker has produced output
but before the runner can persist it. The second process must recover that
in-flight attempt, keep the first two completed children, retry the third, and
assemble the parent.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.runtime import SequentialRunner, TaskOutput, Verification


OBJECTIVE_TITLE = "E2E: durable recovery after process crash"


class FixedDecomposer:
    """Deterministic plan so this test isolates persistence, not model quality."""

    def decompose(self, task: Task) -> tuple[Task, ...] | None:
        if task.parent_id is not None:
            return None
        return tuple(
            Task(
                objective_id=task.objective_id,
                parent_id=task.id,
                title=f"Subtask {number}",
                description=f"Complete independent subtask {number}.",
                acceptance_criteria=("A result is produced.",),
            )
            for number in range(1, 4)
        )


class DeterministicWorker:
    def execute(self, context) -> TaskOutput:
        if context.child_results:
            details = "\n".join(
                f"- {task_id}: {result}"
                for task_id, result in context.child_results
            )
            return TaskOutput(f"Final result assembled from children:\n{details}")
        return TaskOutput(f"Completed: {context.task.title}")


class CrashAfterThirdOutput:
    """Simulate abrupt process death before the third output is persisted."""

    def __init__(self, worker):
        self.worker = worker
        self.calls = 0

    def execute(self, context) -> TaskOutput:
        output = self.worker.execute(context)
        self.calls += 1
        print(
            f"Worker output produced: {context.task.title} "
            f"(call {self.calls})",
            flush=True,
        )
        if self.calls == 3:
            print(
                "SIMULATED CRASH: exiting before the runner saves this output.",
                flush=True,
            )
            sys.stdout.flush()
            os._exit(86)
        return output


class AlwaysAccept:
    def verify(self, task: Task, output: TaskOutput) -> Verification:
        return Verification(True, "Deterministic E2E acceptance.")


def find_objective(store: SQLiteStore) -> dict:
    matches = [
        item for item in store.list_objectives()
        if item["title"] == OBJECTIVE_TITLE
    ]
    if not matches:
        raise SystemExit(
            "Objective not found. Run 'crash' first using the same --db path."
        )
    return matches[0]


def report(store: SQLiteStore, objective_id: str) -> None:
    tasks = store.get_tasks(objective_id)
    statuses = store.get_task_statuses(objective_id)
    print("\nTASK STATES")
    for task in tasks:
        attempts = store.get_attempts(task.id)
        print(
            f"- {task.title}: {statuses[task.id].value}; "
            f"attempts={[item.status for item in attempts]}"
        )
    print("\nRECOVERY EVENTS")
    for event in store.get_events(objective_id):
        if event["event_type"] in {
            "task_recovered", "attempt_finished", "task_status_changed"
        }:
            print(
                f"- {event['event_type']} task={event['task_id']} "
                f"payload={event['payload']}"
            )
    print("\nFINAL RESULT")
    root = next(task for task in tasks if task.parent_id is None)
    print(store.get_result(root.id) or "(not assembled)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("crash", "resume"))
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("./alice-agent-recovery-e2e.sqlite3"),
        help="Persistent SQLite database (default: ./alice-agent-recovery-e2e.sqlite3)",
    )
    args = parser.parse_args()

    store = SQLiteStore(args.db)

    if args.mode == "crash":
        if any(item["title"] == OBJECTIVE_TITLE for item in store.list_objectives()):
            raise SystemExit(
                "This database already contains the test objective. "
                "Use a fresh --db path or remove the old test database."
            )
        objective = Objective(
            title=OBJECTIVE_TITLE,
            description=(
                "Verify that completed subtasks survive a process restart and "
                "an interrupted in-flight attempt is safely retried."
            ),
        )
        root = Task(
            objective_id=objective.id,
            title="Assemble recovery test result",
            description="Combine the three independently completed subtasks.",
            acceptance_criteria=("All three child results are included.",),
        )
        store.create_objective(objective, [root])
        worker = CrashAfterThirdOutput(DeterministicWorker())
        runner = SequentialRunner(
            store, worker, AlwaysAccept(), FixedDecomposer(),
            max_depth=1, max_tasks=8, max_attempts=2,
        )
        print(f"Database: {args.db.resolve()}", flush=True)
        print(f"Objective ID: {objective.id}", flush=True)
        print("Starting; this process is expected to exit with code 86.", flush=True)
        runner.run_ready(objective.id)
        raise SystemExit("Expected simulated crash did not occur.")

    objective = find_objective(store)
    objective_id = str(objective["id"])
    print(f"Resuming objective: {objective_id}")
    runner = SequentialRunner(
        store, DeterministicWorker(), AlwaysAccept(), FixedDecomposer(),
        max_depth=1, max_tasks=8, max_attempts=2,
    )
    completed = runner.run_ready(objective_id)
    print(f"Tasks completed in resumed process: {completed}")
    report(store, objective_id)

    statuses = store.get_task_statuses(objective_id)
    tasks = store.get_tasks(objective_id)
    attempts = [
        attempt for task in tasks for attempt in store.get_attempts(task.id)
    ]
    interrupted = [
        attempt for attempt in attempts
        if attempt.error_category == "interrupted"
    ]
    children = [task for task in tasks if task.parent_id is not None]
    child_attempts = [store.get_attempts(task.id) for task in children]
    completed_children = [
        task for task in children
        if statuses[task.id] == TaskStatus.COMPLETED
    ]
    if (
        len(completed_children) != 3
        or statuses[tasks[0].id] != TaskStatus.COMPLETED
        or len(interrupted) != 1
        or [len(items) for items in child_attempts] != [1, 1, 2]
        or not all(status == TaskStatus.COMPLETED for status in statuses.values())
    ):
        raise SystemExit(
            "RECOVERY TEST FAILED: completed children must not rerun, "
            "and only the interrupted child must receive a second attempt."
        )

    print("\nRECOVERY TEST PASSED")
    print("- Previously completed subtasks were retained.")
    print("- The interrupted attempt was recorded and retried.")
    print("- The parent was assembled and verified after restart.")


if __name__ == "__main__":
    main()
