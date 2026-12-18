import json
import tempfile
import unittest
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.fake_provider import FakeModelProvider
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.runtime import SequentialRunner


class EndToEndAcceptanceTests(unittest.TestCase):
    def test_recursive_work_survives_restart_and_assembles_durable_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "acceptance.sqlite"
            store = SQLiteStore(database)
            objective = Objective(
                "Prepare a verified research brief",
                "Split the brief into bounded work, persist each result, "
                "then assemble and verify the final deliverable.",
            )
            root = Task(
                objective.id, "Complete research brief",
                "Produce a concise brief supported by two work streams.",
                ("The final brief combines both work streams.",),
            )
            store.create_objective(objective, [root])

            # First process: plan the graph and complete its first child.
            first_provider = FakeModelProvider([
                json.dumps({"should_decompose": True, "tasks": [
                    {"title": "Collect evidence", "description": "Collect the first evidence set.",
                     "acceptance_criteria": ["Evidence set is recorded."]},
                    {"title": "Analyze evidence", "description": "Produce the second analysis.",
                     "acceptance_criteria": ["Analysis is recorded."]},
                ]}),
                json.dumps({"should_decompose": False, "tasks": []}),
                json.dumps({"result": "Evidence collected.", "artifacts": [
                    {"name": "evidence", "content": "Source A supports the central finding.",
                     "media_type": "text/plain"}]}),
                json.dumps({"accepted": True, "reason": "Evidence is present."}),
            ])

            # A genuinely new provider instance represents the restarted process.
            resumed_provider = FakeModelProvider([
                json.dumps({"should_decompose": False, "tasks": []}),
                json.dumps({"result": "Evidence analyzed.", "artifacts": [
                    {"name": "analysis", "content": "The finding is consistent across the evidence.",
                     "media_type": "text/plain"}]}),
                json.dumps({"accepted": True, "reason": "Analysis is present."}),
                json.dumps({"result": "Verified research brief.", "artifacts": [
                    {"name": "final-brief",
                     "content": "Finding, evidence, and analysis are combined.",
                     "media_type": "text/plain"}]}),
                json.dumps({"accepted": True,
                            "reason": "Both work streams are combined in the final brief."}),
            ])

            def make_runner(active_store, active_provider):
                return SequentialRunner(
                    active_store,
                    ModelWorker(active_provider),
                    ModelVerifier(active_provider),
                    ModelDecomposer(active_provider),
                    max_depth=2,
                    max_tasks=5,
                    max_attempts=1,
                )

            self.assertEqual(
                make_runner(store, first_provider).run_ready(objective.id, max_tasks=1),
                1,
            )
            children = store.get_children(root.id)
            self.assertEqual(len(children), 2)
            first = children[0]
            self.assertEqual(
                store.get_task_statuses(objective.id)[first.id], TaskStatus.COMPLETED
            )
            self.assertEqual(store.get_result(first.id), "Evidence collected.")
            self.assertEqual(
                [item.content for item in store.get_artifacts(first.id)],
                ["Source A supports the central finding."],
            )
            self.assertEqual(
                [item.status for item in store.get_attempts(first.id)], ["succeeded"]
            )
            self.assertEqual(first_provider.remaining_responses, 0)

            # Reopen SQLite and continue with a new runner and provider.
            restarted_store = SQLiteStore(database)
            self.assertEqual(
                make_runner(restarted_store, resumed_provider).run_ready(objective.id),
                2,
            )

            statuses = restarted_store.get_task_statuses(objective.id)
            self.assertTrue(all(status == TaskStatus.COMPLETED for status in statuses.values()))
            self.assertEqual(
                restarted_store.get_result(root.id), "Verified research brief."
            )
            self.assertEqual(
                [item.content for item in restarted_store.get_artifacts(root.id)],
                ["Finding, evidence, and analysis are combined."],
            )
            self.assertEqual(resumed_provider.remaining_responses, 0)

            roles = [
                dict(request.metadata)["role"]
                for request in first_provider.requests + resumed_provider.requests
            ]
            self.assertEqual(
                roles,
                ["decomposer", "decomposer", "worker", "verifier",
                 "decomposer", "worker", "verifier", "worker", "verifier"],
            )

            # Synthesis receives persisted child outputs, not conversation history.
            payload = json.loads(resumed_provider.requests[-2].user_prompt)
            self.assertEqual(
                [value for _, value in payload["child_results"]],
                ["Evidence collected.", "Evidence analyzed."],
            )
            self.assertEqual(
                {item["name"] for item in payload["child_artifacts"]},
                {"evidence", "analysis"},
            )
            self.assertNotIn("conversation", payload)
            self.assertNotIn("messages", payload)


if __name__ == "__main__":
    unittest.main()
