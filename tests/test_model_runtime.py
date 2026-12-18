import json
import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.fake_provider import FakeModelProvider
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.runtime import SequentialRunner, WorkerContext


class ModelRuntimeIntegrationTests(unittest.TestCase):
    def test_decomposer_maps_model_dependency_keys_to_task_ids(self):
        objective = Objective("Build a guide", "Produce an integrated guide.")
        parent = Task(objective.id, "Build guide", "Build the complete guide", ("Guide exists",))
        provider = FakeModelProvider([
            '{"should_decompose": true, "tasks": ['
            '{"key": "research", "title": "Research", "description": "Gather evidence", '
            '"acceptance_criteria": ["Evidence gathered"], "dependencies": []},'
            '{"key": "write", "title": "Write", "description": "Use research", '
            '"acceptance_criteria": ["Draft written"], "dependencies": ["research"]}'
            ']}'
        ])

        children = ModelDecomposer(provider).decompose(parent)

        self.assertIsNotNone(children)
        research, write = children
        self.assertEqual(write.dependencies, (research.id,))
        self.assertEqual(research.dependencies, ())
        self.assertEqual(research.parent_id, parent.id)
        self.assertEqual(write.parent_id, parent.id)

    def test_planner_prompt_requires_self_contained_supporting_tasks(self):
        objective = Objective("Build a guide", "Produce an integrated guide.")
        parent = Task(objective.id, "Build guide", "Build the complete guide", ("Guide exists",))
        provider = FakeModelProvider([
            '{"should_decompose": false, "tasks": []}'
        ])

        self.assertIsNone(ModelDecomposer(provider).decompose(parent))
        prompt = provider.requests[0].system_prompt
        self.assertIn("self-contained piece of supporting work", prompt)
        self.assertIn("Never create a child for writing", prompt)
        self.assertIn("declare that dependency", prompt)

    def test_worker_receives_previous_attempt_failures(self):
        objective = Objective("Build a guide", "Produce an integrated guide.")
        task = Task(
            objective.id, "Define data structure", "Provide the actual code.",
            ("A concrete data structure is provided",),
        )
        provider = FakeModelProvider([
            '{"result": "class Book: pass", "artifacts": []}'
        ])
        context = WorkerContext(
            objective_id=objective.id,
            task=task,
            input_results=(),
            input_artifacts=(),
            previous_failures=("Attempt 1 (verification): Actual code was missing.",),
        )

        ModelWorker(provider).execute(context)

        payload = json.loads(provider.requests[0].user_prompt)
        self.assertEqual(
            payload["previous_failures"],
            ["Attempt 1 (verification): Actual code was missing."],
        )
        self.assertIn("Correct each reported deficiency",
                      provider.requests[0].system_prompt)

    def test_verifier_rejects_claim_without_implementation_code(self):
        objective = Objective("Build inventory", "Implement a Book data structure.")
        task = Task(
            objective.id,
            "Define Book Data Structure",
            "Define a Python class for a Book.",
            ("A Book class with required fields is implemented.",),
        )
        provider = FakeModelProvider([
            '{"accepted": true, "reason": "The worker says the class exists."}'
        ])
        output = __import__(
            "alice_agent.runtime", fromlist=["TaskOutput"]
        ).TaskOutput(
            "The Book data structure has been defined in book.py.",
        )

        verification = ModelVerifier(provider).verify(task, output)

        self.assertFalse(verification.accepted)
        self.assertIn("supplied no code", verification.reason)
        self.assertEqual(len(provider.requests), 0)

    def test_verifier_acceptance_path_receives_actual_code_artifact(self):
        objective = Objective("Build inventory", "Implement a Book data structure.")
        task = Task(
            objective.id,
            "Define Book Data Structure",
            "Define a Python class for a Book.",
            ("A Book class with required fields is implemented.",),
        )
        provider = FakeModelProvider([
            '{"accepted": true, "reason": "The Book class implementation is present."}'
        ])
        from alice_agent.runtime import Artifact, TaskOutput
        output = TaskOutput(
            "Created book.py.",
            (Artifact(task.id, "book.py", "class Book:\\n    pass", "text/x-python"),),
        )

        verification = ModelVerifier(provider).verify(task, output)

        self.assertTrue(verification.accepted)
        self.assertEqual(len(provider.requests), 1)

    def test_runner_completes_task_through_independent_model_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Prepare a short report", "Produce a concise report.")
            task = Task(
                objective.id,
                "Draft report",
                "Write the report from the supplied brief.",
                ("A report is produced",),
            )
            store.create_objective(objective, [task])

            provider = FakeModelProvider([
                '{"should_decompose": false, "tasks": []}',
                '{"result": "The report is complete.", "artifacts": []}',
                '{"accepted": true, "reason": "The requested report is present."}',
            ])
            runner = SequentialRunner(
                store,
                ModelWorker(provider),
                ModelVerifier(provider),
                ModelDecomposer(provider),
            )

            self.assertEqual(runner.run_ready(objective.id), 1)
            self.assertEqual(
                store.get_task_statuses(objective.id)[task.id],
                TaskStatus.COMPLETED,
            )
            self.assertEqual(
                store.get_result(task.id),
                "The report is complete.",
            )
            self.assertEqual(
                [dict(request.metadata)["role"] for request in provider.requests],
                ["decomposer", "worker", "verifier"],
            )
            self.assertEqual(provider.remaining_responses, 0)
            self.assertTrue(all(not request.metadata == () for request in provider.requests))


if __name__ == "__main__":
    unittest.main()
