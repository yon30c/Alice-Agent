import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from alice_agent.cli import main
from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus


class OperatorCliTests(unittest.TestCase):
    def test_list_and_show_objective(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "agent.db"
            store = SQLiteStore(database)
            objective = Objective("Prepare report", "Research and write a report")
            task = Task(
                objective.id, "Collect evidence", "Find reliable sources",
                ("Evidence is recorded",),
            )
            store.create_objective(objective, [task])
            store.set_task_status(task.id, TaskStatus.RUNNING)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["--db", str(database), "list"]), 0)
            self.assertIn("Prepare report", output.getvalue())
            self.assertIn("[running]", output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["--db", str(database), "show", objective.id]), 0)
            self.assertIn("Collect evidence", output.getvalue())
            self.assertIn(task.id, output.getvalue())

    def test_task_command_shows_attempt_section(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "agent.db"
            store = SQLiteStore(database)
            objective = Objective("Example", "An example")
            task = Task(objective.id, "Inspect", "Inspect something", ())
            store.create_objective(objective, [task])

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["--db", str(database), "task", task.id]), 0)
            self.assertIn("Attempts:", output.getvalue())
            self.assertIn("Side-effecting tool invocations:", output.getvalue())


if __name__ == "__main__":
    unittest.main()
