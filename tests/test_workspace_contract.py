from alice_agent.tools import ToolCall, ToolExecutor
from alice_agent.workspace import build_workspace_registry


class InMemoryWorkspace:
    """Minimal non-local backend proving tools depend on the workspace contract."""

    def __init__(self):
        self.files = {"notes.txt": "OpenHands-inspired workspace"}

    def list_files(self, directory="."):
        return sorted(self.files)

    def read_file(self, path):
        return self.files[path]

    def search_files(self, query, directory="."):
        return []

    def write_file(self, path, content):
        self.files[path] = content
        return {"path": path, "bytes_written": len(content.encode("utf-8"))}

    def edit_file(self, path, old_text, new_text):
        content = self.files[path]
        if content.count(old_text) != 1:
            raise ValueError("expected exactly one match")
        self.files[path] = content.replace(old_text, new_text, 1)
        return {"path": path, "bytes_written": len(self.files[path].encode("utf-8"))}


def test_workspace_tools_accept_an_alternative_backend():
    workspace = InMemoryWorkspace()
    executor = ToolExecutor(build_workspace_registry(workspace))

    result = executor.execute(ToolCall("read_file", {"path": "notes.txt"}))

    assert result.success
    assert result.output == {
        "path": "notes.txt",
        "content": "OpenHands-inspired workspace",
    }
