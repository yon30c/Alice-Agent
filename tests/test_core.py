import tempfile
import unittest
from pathlib import Path

from alice_agent.core import (
    Artifact,
    Objective,
    SQLiteStore,
    Task,
    TaskStatus,
    validate_task_graph,
)


class TaskGraphTests(unittest.TestCase):
    def test_rejects_dependency_cycle(self):
        objective = Objective("Example", "An example objective")
        first = Task(objective.id, "First", "", (), dependencies=("second",), id="first")
        second = Task(objective.id, "Second", "", (), dependencies=("first",), id="second")
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_task_graph([first, second])

    def test_rejects_parent_cycle(self):
        first = Task("objective", "First", "", (), parent_id="second", id="first")
        second = Task("objective", "Second", "", (), parent_id="first", id="second")
        with self.assertRaisesRegex(ValueError, "parent cycle"):
            validate_task_graph([first, second])

    def test_rejects_unknown_dependency(self):
        task = Task("objective", "Task", "", (), dependencies=("missing",))
        with self.assertRaisesRegex(ValueError, "unknown dependencies"):
            validate_task_graph([task])


class SQLiteStoreTests(unittest.TestCase):
    def test_persists_tasks_results_and_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Build a report", "Research and write a report")
            task = Task(objective.id, "Research", "Collect facts", ("Evidence exists",))
            store.create_objective(objective, [task])

            store.set_task_status(task.id, TaskStatus.RUNNING)
            store.set_task_status(task.id, TaskStatus.VERIFYING)
            store.set_task_status(task.id, TaskStatus.COMPLETED)
            store.save_result(
                task.id,
                "Research completed",
                [Artifact(task.id, "findings", "Three verified findings")],
            )

            restored = SQLiteStore(Path(directory) / "agent.db")
            self.assertEqual(restored.get_tasks(objective.id), [task])
            self.assertEqual(
                restored.get_task_statuses(objective.id)[task.id],
                TaskStatus.COMPLETED,
            )
            self.assertEqual(
                restored.get_artifacts(task.id)[0].content,
                "Three verified findings",
            )


if __name__ == "__main__":
    unittest.main()
