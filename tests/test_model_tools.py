import json
import unittest

from alice_agent.providers import ModelResponse, ModelToolCall

from alice_agent.fake_provider import FakeModelProvider
from alice_agent.fake_tools import build_fake_tool_registry
from alice_agent.model_roles import ModelWorker
from alice_agent.runtime import WorkerContext
from alice_agent.core import Task
from alice_agent.tools import ToolExecutor


class ModelToolLoopTests(unittest.TestCase):
    def make_context(self):
        task = Task("objective", "Calculate", "Use the add tool", ("Sum is 42",))
        return WorkerContext(
            objective_id="objective",
            task=task,
            input_results=(),
            input_artifacts=(),
        )

    def test_model_requests_tool_then_uses_result_in_final_answer(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "tool_call",
                "name": "add",
                "arguments": {"left": 19, "right": 23},
            }),
            json.dumps({
                "type": "final",
                "result": "The sum is 42.",
                "artifacts": [],
            }),
        ])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=2)

        output = worker.execute(self.make_context())

        self.assertEqual(output.result, "The sum is 42.")
        self.assertEqual(len(provider.requests), 2)
        second_input = json.loads(provider.requests[1].user_prompt)
        self.assertEqual(second_input["tool_results"][0]["output"], {"sum": 42})
        self.assertTrue(second_input["tool_results"][0]["success"])

    def test_native_tool_call_is_executed_and_result_returns_as_tool_message(self):
        provider = FakeModelProvider([
            ModelResponse("", tool_calls=(
                ModelToolCall("add", {"left": 19, "right": 23}, "call-1"),
            )),
            ModelResponse(json.dumps({
                "type": "final",
                "result": "The sum is 42.",
                "artifacts": [],
            })),
        ])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=2)

        output = worker.execute(self.make_context())

        self.assertEqual(output.result, "The sum is 42.")
        first_request = provider.requests[0]
        tool_names = {item["function"]["name"] for item in first_request.tools}
        self.assertIn("add", tool_names)
        second_messages = provider.requests[1].messages
        self.assertEqual(second_messages[-1]["role"], "tool")
        self.assertEqual(second_messages[-1]["tool_name"], "add")
        tool_result = json.loads(second_messages[-1]["content"])
        self.assertTrue(tool_result["success"])
        self.assertEqual(tool_result["output"], {"sum": 42})

    def test_worker_accepts_artifact_path_alias(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "final",
                "result": "Implemented inventory module.",
                "artifacts": [{
                    "path": "inventory.py",
                    "content": "class InventoryManager:\\n    pass\\n",
                }],
            }),
        ])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry))

        output = worker.execute(self.make_context())

        self.assertEqual(len(output.artifacts), 1)
        self.assertEqual(output.artifacts[0].name, "inventory.py")
        self.assertEqual(output.artifacts[0].content, "class InventoryManager:\\n    pass\\n")

    def test_model_cannot_self_approve_write_tool(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "tool_call",
                "name": "remember",
                "arguments": {"key": "secret", "value": "not stored"},
            }),
            json.dumps({
                "type": "final",
                "result": "The write was not approved.",
                "artifacts": [],
            }),
        ])
        registry, state = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry))

        output = worker.execute(self.make_context())

        self.assertEqual(output.result, "The write was not approved.")
        self.assertEqual(state, {})
        second_input = json.loads(provider.requests[1].user_prompt)
        self.assertFalse(second_input["tool_results"][0]["success"])
        self.assertIn("requires explicit approval",
                      second_input["tool_results"][0]["error_message"])

    def test_application_approval_allows_write_tool(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "tool_call",
                "name": "remember",
                "arguments": {"key": "answer", "value": "42"},
            }),
            json.dumps({
                "type": "final",
                "result": "Stored answer.",
                "artifacts": [],
            }),
        ])
        registry, state = build_fake_tool_registry()
        worker = ModelWorker(
            provider,
            ToolExecutor(registry),
            tool_approval=lambda definition, arguments: (
                definition.name == "remember" and arguments["key"] == "answer"
            ),
        )

        worker.execute(self.make_context())

        self.assertEqual(state, {"answer": "42"})

    def test_invalid_arguments_are_rejected_before_approval_callback(self):
        provider = FakeModelProvider([
            json.dumps({
                "type": "tool_call",
                "name": "remember",
                "arguments": {"key": "answer", "value": 42},
            }),
            json.dumps({
                "type": "final",
                "result": "Invalid tool arguments were rejected.",
                "artifacts": [],
            }),
        ])
        registry, state = build_fake_tool_registry()
        approvals = []
        worker = ModelWorker(
            provider,
            ToolExecutor(registry),
            tool_approval=lambda definition, arguments: approvals.append(
                (definition.name, arguments)
            ) or True,
        )

        worker.execute(self.make_context())

        self.assertEqual(approvals, [])
        self.assertEqual(state, {})
        second_input = json.loads(provider.requests[1].user_prompt)
        self.assertFalse(second_input["tool_results"][0]["success"])
        self.assertIn("must have type 'string'",
                      second_input["tool_results"][0]["error_message"])

    def test_repeated_identical_tool_call_is_stopped(self):
        response = json.dumps({
            "type": "tool_call",
            "name": "add",
            "arguments": {"left": 1},
        })
        provider = FakeModelProvider([
            response,
            response,
            json.dumps({"type": "final", "result": "Recovered.", "artifacts": []}),
        ])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=5)

        output = worker.execute(self.make_context())

        self.assertEqual(output.result, "Recovered.")
        self.assertEqual(len(provider.requests), 3)
        repeated = json.loads(provider.requests[2].user_prompt)["tool_results"][-1]
        self.assertEqual(repeated["error_category"], "RepeatedToolCall")

    def test_repeated_successful_tool_call_gets_one_warning_then_can_recover(self):
        response = json.dumps({
            "type": "tool_call",
            "name": "add",
            "arguments": {"left": 19, "right": 23},
        })
        provider = FakeModelProvider([
            response,
            response,
            json.dumps({"type": "final", "result": "Used the previous result.", "artifacts": []}),
        ])
        registry, state = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=5)

        output = worker.execute(self.make_context())

        self.assertEqual(output.result, "Used the previous result.")
        self.assertEqual(len(provider.requests), 3)
        trace = json.loads(provider.requests[2].user_prompt)["tool_results"]
        self.assertEqual(trace[0]["output"], {"sum": 42})
        repeated = trace[-1]
        self.assertEqual(repeated["error_category"], "RepeatedToolCall")

    def test_repeated_tool_call_loop_is_stopped_after_one_warning(self):
        response = json.dumps({
            "type": "tool_call",
            "name": "add",
            "arguments": {"left": 19, "right": 23},
        })
        provider = FakeModelProvider([response, response, response])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=10)

        with self.assertRaisesRegex(RuntimeError, "Agent stuck: repeated tool call"):
            worker.execute(self.make_context())

        self.assertEqual(len(provider.requests), 3)

    def test_tool_call_limit_is_enforced(self):
        response = json.dumps({
            "type": "tool_call",
            "name": "add",
            "arguments": {"left": 1, "right": 2},
        })
        provider = FakeModelProvider([response, response])
        registry, _ = build_fake_tool_registry()
        worker = ModelWorker(provider, ToolExecutor(registry), max_tool_calls=1)

        with self.assertRaisesRegex(RuntimeError, "maximum number"):
            worker.execute(self.make_context())


if __name__ == "__main__":
    unittest.main()
