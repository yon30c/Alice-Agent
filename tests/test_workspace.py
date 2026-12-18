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
        write = self.executor.execute(ToolCall(
            "write_file", {"path": "src/models.py", "content": "class Book:\n    pass\n"}
        ), approved=True)
        self.assertTrue(write.success)
        self.assertEqual(self.workspace.list_files(), ["src/models.py"])
        self.assertIn("class Book", self.workspace.read_file("src/models.py"))
        self.assertEqual(self.workspace.search_files("Book")[0]["line"], 1)

        edit = self.executor.execute(ToolCall(
            "edit_file", {
                "path": "src/models.py", "old_text": "pass", "new_text": "name = ''"
            }
        ), approved=True)
        self.assertTrue(edit.success)
        self.assertIn("name = ''", self.workspace.read_file("src/models.py"))

    def test_write_requires_approval_and_journal(self):
        result = self.executor.execute(ToolCall(
            "write_file", {"path": "a.txt", "content": "hello"}
        ))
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

    def test_read_rejects_symlink_escape(self):
        outside = self.root.parent / "outside.txt"
        outside.write_text("private", encoding="utf-8")
        (self.root / "escape.txt").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.workspace.read_file("escape.txt")


if __name__ == "__main__":
    unittest.main()
