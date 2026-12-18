import unittest
from types import SimpleNamespace

from pydantic_ai.models.test import TestModel

from alice_agent.core import Task
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.runtime import TaskOutput, Verification, WorkerContext
from alice_agent.tools import ToolDefinition, ToolExecutor, ToolRegistry


class PydanticAIRoleTests(unittest.TestCase):
    def provider(self, model):
        return SimpleNamespace(agent_model=model)

    def test_planner_uses_structured_agent_output(self):
        decomposer = ModelDecomposer(self.provider(TestModel(
            custom_output_args={"should_decompose": False, "tasks": []}
        )))
        task = Task("objective", "Small task", "Do one thing", ("Complete it",))

        self.assertIsNone(decomposer.decompose(task))

    def test_worker_agent_executes_registry_tool_through_tool_executor(self):
        calls = []
        registry = ToolRegistry()
        registry.register(ToolDefinition(
            name="probe",
            description="Record a probe call.",
            input_schema={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
                "additionalProperties": False,
            },
            handler=lambda arguments: calls.append(arguments) or {"received": arguments},
        ))
        model = TestModel(
            call_tools=["probe"],
            custom_output_args={"result": "Tool executed.", "artifacts": []},
        )
        worker = ModelWorker(self.provider(model), ToolExecutor(registry))
        task = Task("objective", "Probe", "Call the probe tool", ("Tool is called",))
        context = WorkerContext("objective", task, (), ())

        output = worker.execute(context)

        self.assertEqual(output.result, "Tool executed.")
        self.assertEqual(len(calls), 1)
        self.assertIn("value", calls[0])

    def test_verifier_uses_structured_agent_output(self):
        verifier = ModelVerifier(self.provider(TestModel(
            custom_output_args={"accepted": True, "reason": "All criteria met."}
        )))
        task = Task("objective", "Explain", "Write a short explanation", ("Explain it",))

        result = verifier.verify(task, TaskOutput("A complete explanation."))

        self.assertEqual(result, Verification(True, "All criteria met."))


if __name__ == "__main__":
    unittest.main()
