import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.fake_provider import FakeModelProvider
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.runtime import SequentialRunner


class ModelRuntimeIntegrationTests(unittest.TestCase):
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
