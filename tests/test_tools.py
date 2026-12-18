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


if __name__ == "__main__":
    unittest.main()
