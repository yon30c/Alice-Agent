import unittest

from alice_agent.fake_tools import build_fake_tool_registry
from alice_agent.tools import ToolCall, ToolExecutor


class ToolExecutorTests(unittest.TestCase):
    def setUp(self):
        registry, self.state = build_fake_tool_registry()
        self.executor = ToolExecutor(registry)

    def test_executes_registered_tool_with_validated_arguments(self):
        result = self.executor.execute(ToolCall("add", {"left": 19, "right": 23}))

        self.assertTrue(result.success)
        self.assertEqual(result.output, {"sum": 42})

    def test_rejects_missing_and_unexpected_arguments(self):
        missing = self.executor.execute(ToolCall("add", {"left": 1}))
        extra = self.executor.execute(
            ToolCall("echo", {"text": "hello", "unexpected": True})
        )

        self.assertFalse(missing.success)
        self.assertIn("Missing required", missing.error_message)
        self.assertFalse(extra.success)
        self.assertIn("Unexpected arguments", extra.error_message)

    def test_rejects_wrong_argument_types_before_handler(self):
        result = self.executor.execute(
            ToolCall("add", {"left": True, "right": 2})
        )

        self.assertFalse(result.success)
        self.assertIn("must have type 'integer'", result.error_message)

    def test_unknown_tool_is_not_invoked(self):
        result = self.executor.execute(ToolCall("shell", {"command": "echo unsafe"}))

        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "ToolError")
        self.assertIn("Unknown tool", result.error_message)

    def test_write_tool_requires_explicit_approval(self):
        denied = self.executor.execute(
            ToolCall("remember", {"key": "answer", "value": "42"})
        )
        self.assertFalse(denied.success)
        self.assertEqual(self.state, {})

        approved = self.executor.execute(
            ToolCall("remember", {"key": "answer", "value": "42"}),
            approved=True,
        )
        self.assertTrue(approved.success)
        self.assertEqual(self.state, {"answer": "42"})

    def test_handler_failure_is_returned_as_structured_error(self):
        registry, _ = build_fake_tool_registry()

        def broken(_arguments):
            raise RuntimeError("fake tool failure")

        from alice_agent.tools import ToolDefinition, ToolPermission
        registry.register(ToolDefinition(
            name="broken",
            description="Always fail for tests.",
            input_schema={"type": "object", "properties": {}},
            handler=broken,
            permission=ToolPermission.READ_ONLY,
        ))
        result = ToolExecutor(registry).execute(ToolCall("broken", {}))

        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "RuntimeError")
        self.assertEqual(result.error_message, "fake tool failure")

    def test_write_tool_requires_journal_by_default(self):
        from alice_agent.tools import ToolDefinition, ToolPermission

        calls = []
        registry = self.executor.registry
        registry.register(ToolDefinition(
            name="external_write",
            description="Represents an external write.",
            input_schema={"type": "object", "properties": {}},
            handler=lambda _arguments: calls.append("ran"),
            permission=ToolPermission.WRITE,
        ))
        result = self.executor.execute(
            ToolCall("external_write", {}), approved=True
        )

        self.assertFalse(result.success)
        self.assertIn("requires a durable action journal", result.error_message)
        self.assertEqual(calls, [])


    def test_write_handler_failure_preserves_original_error_in_journal(self):
        from types import SimpleNamespace
        from alice_agent.tools import ToolDefinition, ToolPermission, ToolRegistry

        class Journal:
            def __init__(self):
                self.finished = None

            def find_reusable_tool_invocation(self, task_id, tool_name, arguments):
                return None

            def start_tool_invocation(
                self, objective_id, task_id, attempt_id, tool_name, arguments
            ):
                return SimpleNamespace(id="invocation-1")

            def finish_tool_invocation(
                self, invocation_id, *, status, output=None,
                error_category=None, error_message=None,
            ):
                self.finished = {
                    "invocation_id": invocation_id,
                    "status": status,
                    "error_category": error_category,
                    "error_message": error_message,
                }

        registry = ToolRegistry()

        def broken(_arguments):
            raise ValueError("edit requires exactly one match; found 0")

        registry.register(ToolDefinition(
            name="edit",
            description="Fails with a predictable write error.",
            input_schema={"type": "object", "properties": {}},
            handler=broken,
            permission=ToolPermission.WRITE,
        ))
        journal = Journal()
        result = ToolExecutor(registry, journal).execute(
            ToolCall("edit", {}),
            approved=True,
            objective_id="objective-1",
            task_id="task-1",
            attempt_id="attempt-1",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "unknown_side_effect")
        self.assertEqual(journal.finished["status"], "unknown")
        self.assertEqual(journal.finished["error_category"], "ValueError")
        self.assertEqual(
            journal.finished["error_message"],
            "ValueError: edit requires exactly one match; found 0",
        )



    def test_write_observation_carries_its_durable_action_id(self):
        from types import SimpleNamespace
        from alice_agent.tools import (
            ToolDefinition, ToolPermission, ToolRegistry,
        )

        class Journal:
            def find_reusable_tool_invocation(self, task_id, tool_name, arguments):
                return None

            def start_tool_invocation(
                self, objective_id, task_id, attempt_id, tool_name, arguments
            ):
                return SimpleNamespace(id="durable-action-1")

            def finish_tool_invocation(
                self, invocation_id, *, status, output=None,
                error_category=None, error_message=None,
            ):
                self.finished_id = invocation_id

        registry = ToolRegistry()
        registry.register(ToolDefinition(
            name="save",
            description="Save one value.",
            input_schema={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
            handler=lambda args: {"saved": args["value"]},
            permission=ToolPermission.WRITE,
        ))
        journal = Journal()
        result = ToolExecutor(registry, journal).execute(
            ToolCall("save", {"value": "hello"}),
            approved=True,
            objective_id="objective-1",
            task_id="task-1",
            attempt_id="attempt-1",
        )

        observation = result.to_observation()
        self.assertEqual(journal.finished_id, "durable-action-1")
        self.assertEqual(observation["action_id"], "durable-action-1")
        self.assertEqual(observation["status"], "succeeded")

    def test_tool_result_exposes_a_structured_observation(self):
        from alice_agent.tools import ToolResult

        observation = ToolResult(
            tool_name="read_file",
            success=True,
            output={"content": "hello"},
            action_id="action-123",
        ).to_observation()

        self.assertEqual(observation, {
            "type": "observation",
            "action_id": "action-123",
            "tool_name": "read_file",
            "status": "succeeded",
            "success": True,
            "output": {"content": "hello"},
            "error_category": None,
            "error_message": None,
            "replayed": False,
        })

    def test_uncertain_tool_result_is_not_reported_as_a_normal_failure(self):
        from alice_agent.tools import ToolResult

        observation = ToolResult(
            tool_name="external_write",
            success=False,
            error_category="unknown_side_effect",
            error_message="outcome uncertain",
            action_id="action-456",
        ).to_observation()

        self.assertEqual(observation["status"], "unknown")
        self.assertEqual(observation["action_id"], "action-456")


if __name__ == "__main__":
    unittest.main()
