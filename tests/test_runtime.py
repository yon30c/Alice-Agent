import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Artifact, Objective, SQLiteStore, Task, TaskStatus
from alice_agent.runtime import (
    SequentialRunner, TaskOutput, Verification, WorkerContext,
)


class RecordingWorker:
    def __init__(self):
        self.contexts = []

    def execute(self, context: WorkerContext) -> TaskOutput:
        self.contexts.append(context)
        if context.task.title == "Prepare":
            artifact = Artifact(context.task.id, "notes", "prepared evidence")
            return TaskOutput("Prepared", (artifact,))
        return TaskOutput("Finished")


class AcceptAll:
    def verify(self, task, output):
        return Verification(True)


class RunnerTests(unittest.TestCase):
    def test_fresh_context_and_explicit_dependency_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Complete work", "Two dependent tasks")
            first = Task(objective.id, "Prepare", "Prepare inputs", ("Notes exist",))
            second = Task(
                objective.id, "Finish", "Use prepared inputs", ("Work is done",),
                dependencies=(first.id,),
            )
            store.create_objective(objective, [first, second])
            worker = RecordingWorker()
            runner = SequentialRunner(store, worker, AcceptAll())

            self.assertEqual(runner.run_ready(objective.id), 2)
            self.assertEqual(len(worker.contexts), 2)
            self.assertEqual(worker.contexts[0].conversation, ())
            self.assertEqual(worker.contexts[1].conversation, ())
            self.assertEqual(worker.contexts[1].input_results, ((first.id, "Prepared"),))
            self.assertEqual(worker.contexts[0].input_results, ())
            self.assertEqual(worker.contexts[0].input_artifacts, ())
            self.assertEqual(
                [item.content for item in worker.contexts[1].input_artifacts],
                ["prepared evidence"],
            )
            self.assertTrue(
                all(status == TaskStatus.COMPLETED
                    for status in store.get_task_statuses(objective.id).values())
            )


if __name__ == "__main__":
    unittest.main()
