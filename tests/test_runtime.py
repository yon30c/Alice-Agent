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


class RecursiveDecomposer:
    def decompose(self, task):
        if task.title == "Big objective":
            return (
                Task(task.objective_id, "Research", "Research track", ("Research done",),
                     parent_id=task.id),
                Task(task.objective_id, "Write", "Writing track", ("Writing done",),
                     parent_id=task.id),
            )
        if task.title == "Research":
            return (
                Task(task.objective_id, "Find sources", "Find sources", ("Sources found",),
                     parent_id=task.id),
                Task(task.objective_id, "Analyze sources", "Analyze sources",
                     ("Analysis done",), parent_id=task.id),
            )
        return None


class TreeWorker:
    def __init__(self):
        self.contexts = []

    def execute(self, context):
        self.contexts.append(context)
        if context.child_results:
            return TaskOutput(
                f"Assembled {context.task.title}: "
                + ", ".join(result for _, result in context.child_results)
            )
        return TaskOutput(f"Done: {context.task.title}")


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

    def test_recursive_decomposition_and_parent_assembly(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Large goal", "Must be split more than once")
            root = Task(objective.id, "Big objective", "Complete a large goal", ("Done",))
            store.create_objective(objective, [root])
            worker = TreeWorker()
            runner = SequentialRunner(
                store, worker, AcceptAll(), RecursiveDecomposer(),
                max_depth=2, max_tasks=10,
            )

            self.assertEqual(runner.run_ready(objective.id), 5)
            statuses = store.get_task_statuses(objective.id)
            self.assertTrue(all(status == TaskStatus.COMPLETED for status in statuses.values()))
            root_context = next(c for c in worker.contexts if c.task.id == root.id)
            self.assertEqual(len(root_context.child_results), 2)
            research_context = next(
                c for c in worker.contexts if c.task.title == "Research"
            )
            self.assertEqual(len(research_context.child_results), 2)
            self.assertTrue(all(c.conversation == () for c in worker.contexts))
            self.assertEqual(len(store.get_tasks(objective.id)), 5)

    def test_depth_limit_prevents_further_decomposition(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "agent.db")
            objective = Objective("Bounded", "Respect configured depth")
            root = Task(objective.id, "Big objective", "Work", ("Done",))
            store.create_objective(objective, [root])
            worker = TreeWorker()
            runner = SequentialRunner(
                store, worker, AcceptAll(), RecursiveDecomposer(),
                max_depth=0, max_tasks=1,
            )

            self.assertEqual(runner.run_ready(objective.id), 1)
            self.assertEqual(len(store.get_tasks(objective.id)), 1)
            self.assertEqual(store.get_task_statuses(objective.id)[root.id],
                             TaskStatus.COMPLETED)


if __name__ == "__main__":
    unittest.main()
