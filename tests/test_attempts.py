import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.runtime import (
    SequentialRunner, TaskOutput, Verification, WorkerContext,
)


class FlakyWorker:
    def __init__(self):
        self.calls = []

    def execute(self, context: WorkerContext) -> TaskOutput:
        self.calls.append(context)
        if len(self.calls) == 1:
            raise RuntimeError("temporary model timeout")
        return TaskOutput("Finished after retry")


class AlwaysAccept:
    def verify(self, task, output):
        return Verification(True, "accepted")


class AlwaysReject:
    def verify(self, task, output):
        return Verification(False, "missing required evidence")


class FlakyDecomposer:
    def __init__(self):
        self.feedback = []

    def decompose_with_feedback(self, task, previous_failures):
        self.feedback.append(previous_failures)
        if len(self.feedback) == 1:
            raise RuntimeError("temporary planner timeout")
        return None


class ExhaustingDecomposer:
    def decompose(self, task):
        if task.title == "Planner fails":
            raise ValueError("invalid planning response")
        return None


class SimpleWorker:
    def execute(self, context):
        return TaskOutput("Attempted output")


class AttemptLifecycleTests(unittest.TestCase):
    def make_store(self, directory):
        store = SQLiteStore(Path(directory) / "agent.db")
        objective = Objective("Complete task", "Retry safely")
        task = Task(objective.id, "Work", "Perform work", ("Evidence exists",))
        store.create_objective(objective, [task])
        return store, objective, task

    def test_transient_worker_error_retries_with_fresh_context_and_failure_note(self):
        with tempfile.TemporaryDirectory() as directory:
            store, objective, task = self.make_store(directory)
            worker = FlakyWorker()
            runner = SequentialRunner(
                store, worker, AlwaysAccept(), max_attempts=2
            )

            self.assertEqual(runner.run_ready(objective.id), 1)
            attempts = store.get_attempts(task.id)
            self.assertEqual([item.status for item in attempts], ["failed", "succeeded"])
            self.assertEqual(attempts[0].error_category, "RuntimeError")
            self.assertIn("temporary model timeout", attempts[0].error_message)
            self.assertEqual(
                store.get_task_statuses(objective.id)[task.id],
                TaskStatus.COMPLETED,
            )
            self.assertEqual(len(worker.calls), 2)
            self.assertEqual(worker.calls[0].conversation, ())
            self.assertEqual(worker.calls[1].conversation, ())
            self.assertIn("temporary model timeout", worker.calls[1].previous_failures[0])

    def test_verification_rejection_exhausts_attempt_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            store, objective, task = self.make_store(directory)
            runner = SequentialRunner(
                store, SimpleWorker(), AlwaysReject(), max_attempts=2
            )

            self.assertEqual(runner.run_ready(objective.id), 0)
            attempts = store.get_attempts(task.id)
            self.assertEqual(len(attempts), 2)
            self.assertTrue(all(item.status == "failed" for item in attempts))
            self.assertTrue(all(item.error_category == "verification" for item in attempts))
            self.assertEqual(
                store.get_task_statuses(objective.id)[task.id],
                TaskStatus.FAILED,
            )

    def test_interruption_during_verification_recovers_in_fresh_attempt(self):
        class SimulatedProcessCrash(BaseException):
            pass

        class CrashOnceVerifier:
            def __init__(self):
                self.calls = 0

            def verify(self, task, output):
                self.calls += 1
                if self.calls == 1:
                    raise SimulatedProcessCrash("process stopped during verification")
                return Verification(True, "accepted after restart")

        class ChangingWorker:
            def __init__(self):
                self.calls = []

            def execute(self, context):
                self.calls.append(context)
                number = len(self.calls)
                return TaskOutput(
                    f"Result from attempt {number}",
                    ( __import__("alice_agent.core", fromlist=["Artifact"]).Artifact(
                        context.task.id, f"artifact-{number}", f"content-{number}"
                    ),),
                )

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "agent.db"
            store = SQLiteStore(database)
            objective = Objective("Recover verification", "Do not trust an interrupted verification")
            task = Task(objective.id, "Work", "Produce a result", ("Result is accepted",))
            store.create_objective(objective, [task])
            worker = ChangingWorker()
            verifier = CrashOnceVerifier()

            runner = SequentialRunner(store, worker, verifier, max_attempts=2)
            with self.assertRaises(SimulatedProcessCrash):
                runner.run_ready(objective.id)

            # The worker output was persisted, but the task was never verified.
            self.assertEqual(store.get_task_statuses(objective.id)[task.id], TaskStatus.VERIFYING)
            self.assertEqual(store.get_result(task.id), "Result from attempt 1")
            self.assertEqual(
                [item.content for item in store.get_artifacts(task.id)], ["content-1"]
            )
            self.assertEqual(store.get_attempts(task.id)[0].status, "running")

            # A new store/runner represents a process restart. Recovery must not
            # treat the saved-but-unverified result as completed.
            restarted_store = SQLiteStore(database)
            restarted_runner = SequentialRunner(
                restarted_store, worker, verifier, max_attempts=2
            )
            self.assertEqual(restarted_runner.run_ready(objective.id), 1)

            attempts = restarted_store.get_attempts(task.id)
            self.assertEqual([item.status for item in attempts], ["failed", "succeeded"])
            self.assertEqual(attempts[0].error_category, "interrupted")
            self.assertEqual(
                restarted_store.get_task_statuses(objective.id)[task.id],
                TaskStatus.COMPLETED,
            )
            self.assertEqual(restarted_store.get_result(task.id), "Result from attempt 2")
            self.assertEqual(
                [item.content for item in restarted_store.get_artifacts(task.id)],
                ["content-2"],
            )
            self.assertEqual(len(worker.calls), 2)
            self.assertTrue(all(context.conversation == () for context in worker.calls))

    def test_planner_retries_with_durable_failure_feedback(self):
        with tempfile.TemporaryDirectory() as directory:
            store, objective, task = self.make_store(directory)
            decomposer = FlakyDecomposer()
            runner = SequentialRunner(
                store, SimpleWorker(), AlwaysAccept(), decomposer,
                max_planning_attempts=2,
            )

            self.assertEqual(runner.run_ready(objective.id), 1)
            self.assertEqual(decomposer.feedback, [(), (
                "Attempt 1 (RuntimeError): temporary planner timeout",
            )])
            with store._connect() as db:
                events = db.execute(
                    "SELECT event_type, payload FROM events WHERE task_id = ? "
                    "ORDER BY created_at, rowid", (task.id,)
                ).fetchall()
            event_types = [row["event_type"] for row in events]
            self.assertIn("planning_attempt_failed", event_types)
            self.assertIn("planning_attempt_succeeded", event_types)
            self.assertEqual(
                store.get_task_statuses(objective.id)[task.id],
                TaskStatus.COMPLETED,
            )

    def test_planner_exhaustion_fails_only_its_task(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Mixed work", "One planning failure and one independent task")
            failing = Task(objective.id, "Planner fails", "Cannot be planned", ("Done",))
            independent = Task(objective.id, "Independent", "Can proceed", ("Done",))
            store.create_objective(objective, [failing, independent])
            runner = SequentialRunner(
                store, SimpleWorker(), AlwaysAccept(), ExhaustingDecomposer(),
                max_planning_attempts=2,
            )

            self.assertEqual(runner.run_ready(objective.id), 1)
            statuses = store.get_task_statuses(objective.id)
            self.assertEqual(statuses[failing.id], TaskStatus.FAILED)
            self.assertEqual(statuses[independent.id], TaskStatus.COMPLETED)
            with store._connect() as db:
                failures = db.execute(
                    "SELECT COUNT(*) FROM events WHERE task_id = ? "
                    "AND event_type = 'planning_attempt_failed'", (failing.id,)
                ).fetchone()[0]
            self.assertEqual(failures, 2)

    def test_interrupted_running_attempt_is_closed_during_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            store, objective, task = self.make_store(directory)
            store.set_task_status(task.id, TaskStatus.RUNNING)
            started = store.start_attempt(task.id)

            self.assertEqual(store.recover_incomplete_tasks(objective.id), 1)
            attempt = store.get_attempts(task.id)[0]
            self.assertEqual(attempt.id, started.id)
            self.assertEqual(attempt.status, "failed")
            self.assertEqual(attempt.error_category, "interrupted")
            self.assertIsNotNone(attempt.finished_at)
            self.assertEqual(
                store.get_task_statuses(objective.id)[task.id],
                TaskStatus.PENDING,
            )


if __name__ == "__main__":
    unittest.main()
