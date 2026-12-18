import tempfile
import unittest
from pathlib import Path

from alice_agent.workspace import (
    Workspace, approve_workspace_write, build_workspace_registry,
)
from alice_agent.tools import ToolCall, ToolExecutor, ToolPermission


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.workspace = Workspace(self.root)
        self.executor = ToolExecutor(build_workspace_registry(self.workspace))

    def tearDown(self):
        self.temp.cleanup()

    def test_create_list_read_search_and_edit_files(self):
        self.workspace.write_file(
            "src/models.py", "class Book:\n    pass\n"
        )
        self.assertEqual(self.workspace.list_files(), ["src/models.py"])
        self.assertEqual(self.workspace.list_files(""), ["src/models.py"])
        self.assertIn("class Book", self.workspace.read_file("src/models.py"))
        self.assertEqual(self.workspace.search_files("Book")[0]["line"], 1)
        self.assertEqual(self.workspace.search_files("Book", ""), self.workspace.search_files("Book"))

        self.workspace.edit_file("src/models.py", "pass", "name = ''")
        self.assertIn("name = ''", self.workspace.read_file("src/models.py"))

    def test_write_requires_approval_and_journal(self):
        result = self.executor.execute(ToolCall(
            "write_file", {"path": "a.txt", "content": "hello"}
        ), approved=True)
        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "ToolError")
        self.assertFalse((self.root / "a.txt").exists())
        definition = self.executor.registry.get("write_file")
        self.assertEqual(definition.permission, ToolPermission.WRITE)
        self.assertTrue(approve_workspace_write(definition, {}))

    def test_rejects_traversal_and_absolute_paths(self):
        for path in ("../outside.txt", str(self.root / "outside.txt")):
            with self.assertRaises(ValueError):
                self.workspace.write_file(path, "no")
        self.assertFalse((self.root.parent / "outside.txt").exists())

    def test_edit_requires_exactly_one_match(self):
        self.workspace.write_file("duplicate.txt", "x x")
        with self.assertRaisesRegex(ValueError, "exactly one match"):
            self.workspace.edit_file("duplicate.txt", "x", "y")


    def test_edit_no_match_is_recorded_as_known_failure_not_unknown_side_effect(self):
        from types import SimpleNamespace

        class Journal:
            def __init__(self):
                self.finished = None

            def find_reusable_tool_invocation(self, task_id, tool_name, arguments):
                return None

            def start_tool_invocation(
                self, objective_id, task_id, attempt_id, tool_name, arguments
            ):
                return SimpleNamespace(id="edit-1")

            def finish_tool_invocation(
                self, invocation_id, *, status, output=None,
                error_category=None, error_message=None,
            ):
                self.finished = {
                    "status": status,
                    "error_category": error_category,
                    "error_message": error_message,
                }

        self.workspace.write_file("inventory.py", "def search_catalog(): pass\\n")
        journal = Journal()
        executor = ToolExecutor(
            build_workspace_registry(self.workspace), journal
        )
        result = executor.execute(
            ToolCall("edit_file", {
                "path": "inventory.py",
                "old_text": "def search_catalog():\\n    pass",
                "new_text": "def list_low_stock():\\n    pass",
            }),
            approved=True,
            objective_id="objective-1",
            task_id="task-1",
            attempt_id="attempt-1",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_category, "ToolError")
        self.assertIn("exactly one match", result.error_message)
        self.assertEqual(journal.finished["status"], "failed")
        self.assertEqual(journal.finished["error_category"], "ToolError")
        self.assertEqual(
            self.workspace.read_file("inventory.py"),
            "def search_catalog(): pass\\n",
        )

    def test_read_rejects_symlink_escape(self):
        outside = self.root.parent / "outside.txt"
        outside.write_text("private", encoding="utf-8")
        (self.root / "escape.txt").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.workspace.read_file("escape.txt")


if __name__ == "__main__":
    unittest.main()
