import json
import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.fake_tools import build_fake_tool_registry
from alice_agent.fake_provider import FakeModelProvider
from alice_agent.model_roles import ModelWorker
from alice_agent.runtime import WorkerContext
from alice_agent.tools import ToolCall, ToolDefinition, ToolExecutor, ToolPermission


class ActionJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SQLiteStore(Path(self.temp.name) / "journal.sqlite")
        self.objective = Objective("Test objective", "Exercise durable actions")
        self.task = Task(
            self.objective.id, "Write value", "Persist one value", ("Value stored",)
        )
        self.store.create_objective(self.objective, [self.task])
        self.store.set_task_status(self.task.id, TaskStatus.RUNNING)
        self.attempt = self.store.start_attempt(self.task.id)
        self.registry, self.state = build_fake_tool_registry()

    def test_approved_write_is_journaled_before_and_after_execution(self):
        executor = ToolExecutor(self.registry, journal=self.store)
        result = executor.execute(
            ToolCall("remember", {"key": "answer", "value": "42"}),
            approved=True, objective_id=self.objective.id,
            task_id=self.task.id, attempt_id=self.attempt.id,
        )
        self.assertTrue(result.success)
        self.assertEqual(self.state, {"answer": "42"})
        invocations = self.store.get_tool_invocations(self.task.id)
        self.assertEqual(len(invocations), 1)
        self.assertEqual(invocations[0].status, "succeeded")
        self.assertEqual(json.loads(invocations[0].arguments), {
            "key": "answer", "value": "42"
        })
        self.assertEqual(json.loads(invocations[0].output), {"stored": True, "key": "answer"})

    def test_failed_write_is_marked_unknown_in_durable_journal(self):
        def broken_write(_arguments):
            raise RuntimeError("write failed after request")

        self.registry.register(ToolDefinition(
            name="broken_write",
            description="A write that fails after invocation begins.",
            input_schema={"type": "object", "properties": {}},
            handler=broken_write,
            permission=ToolPermission.WRITE,
        ))
        result = ToolExecutor(self.registry, journal=self.store).execute(
            ToolCall("broken_write", {}),
            approved=True, objective_id=self.objective.id,
            task_id=self.task.id, attempt_id=self.attempt.id,
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "unknown_side_effect")
        invocation = self.store.get_tool_invocations(self.task.id)[0]
        self.assertEqual(invocation.status, "unknown")
        self.assertEqual(invocation.error_category, "RuntimeError")

    def test_interrupted_running_action_becomes_unknown_and_is_not_replayed(self):
        invocation = self.store.start_tool_invocation(
            self.objective.id, self.task.id, self.attempt.id,
            "remember", {"key": "answer", "value": "42"},
        )
        self.assertEqual(self.store.recover_incomplete_tasks(self.objective.id), 1)
        recovered = self.store.get_tool_invocations(self.task.id)
        self.assertEqual(recovered[0].id, invocation.id)
        self.assertEqual(recovered[0].status, "unknown")
        self.assertIn("may have occurred", recovered[0].error_message)
        self.assertEqual(
            self.store.get_task_statuses(self.objective.id)[self.task.id],
            TaskStatus.BLOCKED,
        )
        self.assertEqual(self.state, {})
        self.assertEqual(len(self.store.get_tool_invocations(self.task.id)), 1)

    def test_model_worker_uses_attempt_context_for_durable_journal(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "tool_call", "name": "remember",
                "arguments": {"key": "answer", "value": "42"},
            }),
            json.dumps({
                "type": "final", "result": "Stored.", "artifacts": [],
            }),
        ])
        worker = ModelWorker(
            provider, ToolExecutor(self.registry, journal=self.store),
            tool_approval=lambda _definition, _arguments: True,
        )
        context = WorkerContext(
            objective_id=self.objective.id, task=self.task,
            input_results=(), input_artifacts=(), attempt_id=self.attempt.id,
        )

        output = worker.execute(context)

        self.assertEqual(output.result, "Stored.")
        invocation = self.store.get_tool_invocations(self.task.id)[0]
        self.assertEqual(invocation.attempt_id, self.attempt.id)
        self.assertEqual(invocation.status, "succeeded")
        self.assertEqual(self.state, {"answer": "42"})

    def test_unknown_action_must_be_reconciled_before_task_can_resume(self):
        invocation = self.store.start_tool_invocation(
            self.objective.id, self.task.id, self.attempt.id,
            "remember", {"key": "answer", "value": "42"},
        )
        self.store.finish_tool_invocation(
            invocation.id, status="unknown",
            error_category="interrupted", error_message="External outcome uncertain",
        )
        self.store.set_task_status(self.task.id, TaskStatus.BLOCKED)

        with self.assertRaisesRegex(ValueError, "must be reconciled"):
            self.store.resume_blocked_task(self.task.id)
        with self.assertRaisesRegex(ValueError, "note is required"):
            self.store.reconcile_tool_invocation(
                invocation.id, outcome="succeeded", output={"stored": True}
            )

        self.store.reconcile_tool_invocation(
            invocation.id, outcome="succeeded",
            output={"stored": True}, note="Checked remote record; value exists.",
        )
        self.store.resume_blocked_task(self.task.id)
        self.assertEqual(
            self.store.get_task_statuses(self.objective.id)[self.task.id],
            TaskStatus.PENDING,
        )
        self.assertEqual(self.store.get_tool_invocations(self.task.id)[0].status, "succeeded")

    def test_resumed_task_reuses_confirmed_write_instead_of_replaying_it(self):
        first = self.store.start_tool_invocation(
            self.objective.id, self.task.id, self.attempt.id,
            "remember", {"key": "answer", "value": "42"},
        )
        self.store.finish_tool_invocation(
            first.id, status="unknown",
            error_category="interrupted", error_message="External outcome uncertain",
        )
        self.store.set_task_status(self.task.id, TaskStatus.BLOCKED)
        self.store.reconcile_tool_invocation(
            first.id, outcome="succeeded", output={"stored": True},
            note="Verified the external record already exists.",
        )
        self.store.resume_blocked_task(self.task.id)
        self.store.set_task_status(self.task.id, TaskStatus.RUNNING)
        next_attempt = self.store.start_attempt(self.task.id)

        executor = ToolExecutor(self.registry, journal=self.store)
        result = executor.execute(
            ToolCall("remember", {"key": "answer", "value": "42"}),
            approved=True, objective_id=self.objective.id,
            task_id=self.task.id, attempt_id=next_attempt.id,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.output, {"stored": True})
        self.assertEqual(self.state, {})
        self.assertEqual(len(self.store.get_tool_invocations(self.task.id)), 1)

    def test_confirmed_failed_action_can_be_retried_after_reconciliation(self):
        first = self.store.start_tool_invocation(
            self.objective.id, self.task.id, self.attempt.id,
            "remember", {"key": "answer", "value": "42"},
        )
        self.store.finish_tool_invocation(
            first.id, status="unknown",
            error_category="interrupted", error_message="External outcome uncertain",
        )
        self.store.set_task_status(self.task.id, TaskStatus.BLOCKED)
        self.store.reconcile_tool_invocation(
            first.id, outcome="failed",
            note="Checked remote system; no record was created.",
        )
        self.store.resume_blocked_task(self.task.id)
        self.store.set_task_status(self.task.id, TaskStatus.RUNNING)
        next_attempt = self.store.start_attempt(self.task.id)

        result = ToolExecutor(self.registry, journal=self.store).execute(
            ToolCall("remember", {"key": "answer", "value": "42"}),
            approved=True, objective_id=self.objective.id,
            task_id=self.task.id, attempt_id=next_attempt.id,
        )

        self.assertTrue(result.success)
        self.assertEqual(self.state, {"answer": "42"})
        invocations = self.store.get_tool_invocations(self.task.id)
        self.assertEqual(len(invocations), 2)
        self.assertEqual(invocations[0].status, "failed")
        self.assertEqual(invocations[1].status, "succeeded")


if __name__ == "__main__":
    unittest.main()
