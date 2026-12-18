import unittest

from alice_agent.core import Objective, Task
from alice_agent.fake_provider import FakeModelProvider
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.providers import ModelRequest, ModelResponse
from alice_agent.response_schemas import (
    PLANNER_RESPONSE_SCHEMA,
    VERIFIER_RESPONSE_SCHEMA,
    WORKER_RESPONSE_SCHEMA,
)
from alice_agent.runtime import TaskOutput, WorkerContext


class ProviderTests(unittest.TestCase):
    def test_fake_provider_is_stateless_and_records_independent_requests(self):
        provider = FakeModelProvider(["first", ModelResponse("second")])
        first = ModelRequest("system A", "prompt A")
        second = ModelRequest("system B", "prompt B")
        self.assertEqual(provider.generate(first).content, "first")
        self.assertEqual(provider.generate(second).content, "second")
        self.assertEqual(provider.requests, [first, second])
        self.assertEqual(provider.remaining_responses, 0)
        with self.assertRaises(RuntimeError):
            provider.generate(second)

    def test_model_roles_make_separate_role_tagged_calls(self):
        objective = Objective("Goal", "Description")
        task = Task(objective.id, "Do work", "Work description", ("A result exists",))
        provider = FakeModelProvider([
            '{"should_decompose": false, "tasks": []}',
            '{"result": "Done", "artifacts": [{"name": "notes", "content": "Evidence"}]}',
            '{"accepted": true, "reason": "The criterion is met."}',
        ])

        self.assertIsNone(ModelDecomposer(provider).decompose(task))
        context = WorkerContext(objective.id, task, (), ())
        output = ModelWorker(provider).execute(context)
        verification = ModelVerifier(provider).verify(task, output)

        self.assertEqual(output.result, "Done")
        self.assertEqual(output.artifacts[0].content, "Evidence")
        self.assertTrue(verification.accepted)
        self.assertEqual(
            [dict(request.metadata)["role"] for request in provider.requests],
            ["decomposer", "worker", "verifier"],
        )
        self.assertEqual(
            [request.response_format for request in provider.requests],
            [
                PLANNER_RESPONSE_SCHEMA,
                WORKER_RESPONSE_SCHEMA,
                VERIFIER_RESPONSE_SCHEMA,
            ],
        )
        self.assertNotIn("prompt A", provider.requests[1].user_prompt)

    def test_worker_prompt_requires_complete_artifact_objects(self):
        objective = Objective("Goal", "Description")
        task = Task(objective.id, "Do work", "Produce a useful result", ("A result exists",))
        provider = FakeModelProvider([
            '{"result": "Useful result", "artifacts": []}'
        ])

        ModelWorker(provider).execute(WorkerContext(objective.id, task, (), ()))
        prompt = provider.requests[0].system_prompt
        self.assertIn("Each artifact must be one complete object", prompt)
        self.assertIn("Never split one artifact across multiple array items", prompt)
        self.assertIn("Treat a design or analysis task's stated scope as sufficient input", prompt)

    def test_decomposer_creates_children_with_parent_link(self):
        objective = Objective("Goal", "Description")
        task = Task(objective.id, "Large task", "Too broad", ("Complete",))
        provider = FakeModelProvider([
            '{"should_decompose": true, "tasks": ['
            '{"key": "part1", "title": "Part 1", "description": "First", '
            '"acceptance_criteria": ["First done"], "dependencies": []}]}'
        ])
        children = ModelDecomposer(provider).decompose(task)
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0].parent_id, task.id)
        self.assertEqual(children[0].objective_id, objective.id)

    def test_invalid_model_json_is_rejected(self):
        objective = Objective("Goal", "Description")
        task = Task(objective.id, "Task", "Description", ("Done",))
        provider = FakeModelProvider(["not json"])
        with self.assertRaises(ValueError):
            ModelDecomposer(provider).decompose(task)


if __name__ == "__main__":
    unittest.main()
