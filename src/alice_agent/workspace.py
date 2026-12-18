"""A small, path-confined filesystem workspace for agent tasks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .tools import ToolDefinition, ToolError, ToolPermission, ToolRegistry
from .workspace_contract import WorkspaceBackend


MAX_FILE_BYTES = 1_000_000
MAX_LIST_ENTRIES = 500
MAX_SEARCH_MATCHES = 100


class Workspace:
    """Filesystem access confined to one objective's workspace directory."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, value: str, *, allow_root: bool = False) -> Path:
        if not isinstance(value, str):
            raise ValueError("path must be a relative path")
        if not value.strip():
            if allow_root:
                value = "."
            else:
                raise ValueError("path must be a non-empty relative path")
        candidate = Path(value)
        if candidate.is_absolute():
            raise ValueError("absolute paths are not allowed")
        resolved = (self.root / candidate).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("path escapes the workspace") from exc
        if resolved == self.root and not allow_root:
            raise ValueError("the workspace root is not a file")
        return resolved

    def list_files(self, directory: str = ".") -> list[str]:
        target = self._path(directory, allow_root=True)
        if not target.exists():
            raise FileNotFoundError(directory)
        if not target.is_dir():
            raise ValueError("path is not a directory")
        entries = []
        for item in target.rglob("*"):
            if not item.is_file():
                continue
            safe_item = self._path(item.relative_to(self.root).as_posix())
            entries.append(safe_item.relative_to(self.root).as_posix())
        entries.sort()
        return entries[:MAX_LIST_ENTRIES]

    def read_file(self, path: str) -> str:
        target = self._path(path)
        if not target.is_file():
            raise FileNotFoundError(path)
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"file exceeds {MAX_FILE_BYTES} byte limit")
        return target.read_text(encoding="utf-8")

    def search_files(self, query: str, directory: str = ".") -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query:
            raise ValueError("query must be a non-empty string")
        target = self._path(directory, allow_root=True)
        if not target.is_dir():
            raise FileNotFoundError(directory)
        matches: list[dict[str, Any]] = []
        for file_path in sorted(target.rglob("*")):
            if not file_path.is_file():
                continue
            safe_path = self._path(file_path.relative_to(self.root).as_posix())
            if safe_path.stat().st_size > MAX_FILE_BYTES:
                continue
            try:
                lines = safe_path.read_text(encoding="utf-8").splitlines()
            except UnicodeDecodeError:
                continue
            for line_number, line in enumerate(lines, 1):
                if query.casefold() in line.casefold():
                    matches.append({
                        "path": safe_path.relative_to(self.root).as_posix(),
                        "line": line_number,
                        "text": line[:500],
                    })
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        return matches
        return matches

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        target = self._path(path)
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise ValueError(f"content exceeds {MAX_FILE_BYTES} byte limit")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-resolve after creating parents to guard against symlink traversal.
        target = self._path(path)
        target.write_text(content, encoding="utf-8")
        return {"path": target.relative_to(self.root).as_posix(), "bytes_written": len(encoded)}

    def edit_file(self, path: str, old_text: str, new_text: str) -> dict[str, Any]:
        if not isinstance(old_text, str) or not old_text:
            raise ValueError("old_text must be a non-empty string")
        if not isinstance(new_text, str):
            raise ValueError("new_text must be a string")
        content = self.read_file(path)
        occurrences = content.count(old_text)
        if occurrences != 1:
            raise ToolError(
                f"edit requires exactly one match; found {occurrences}"
            )
        updated = content.replace(old_text, new_text, 1)
        return self.write_file(path, updated)


def build_workspace_registry(workspace: WorkspaceBackend) -> ToolRegistry:
    """Register the five workspace tools; writes remain approval-gated."""
    registry = ToolRegistry()

    def register(name: str, description: str, properties: dict[str, Any],
                 required: list[str], handler, permission=ToolPermission.READ_ONLY):
        registry.register(ToolDefinition(
            name=name,
            description=description,
            input_schema={
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
            handler=handler,
            permission=permission,
            requires_journal=True,
        ))

    register(
        "list_files", "List files in the workspace or a subdirectory.",
        {"directory": {"type": "string"}}, [], 
        lambda args: workspace.list_files(args.get("directory", ".")),
    )
    register(
        "read_file", "Read a UTF-8 text file from the workspace.",
        {"path": {"type": "string"}}, ["path"],
        lambda args: {"path": args["path"], "content": workspace.read_file(args["path"])},
    )
    register(
        "search_files", "Find lines containing text in workspace files.",
        {"query": {"type": "string"}, "directory": {"type": "string"}},
        ["query"], lambda args: workspace.search_files(
            args["query"], args.get("directory", ".")
        ),
    )
    register(
        "write_file", "Create or replace a UTF-8 text file in the workspace.",
        {"path": {"type": "string"}, "content": {"type": "string"}},
        ["path", "content"],
        lambda args: workspace.write_file(args["path"], args["content"]),
        ToolPermission.WRITE,
    )
    register(
        "edit_file", "Replace one exact text occurrence in a workspace file.",
        {"path": {"type": "string"}, "old_text": {"type": "string"},
         "new_text": {"type": "string"}},
        ["path", "old_text", "new_text"],
        lambda args: workspace.edit_file(
            args["path"], args["old_text"], args["new_text"]
        ),
        ToolPermission.WRITE,
    )
    return registry


def approve_workspace_write(definition: ToolDefinition, _arguments: dict[str, Any]) -> bool:
    """Explicit application policy for writes confined to the task workspace."""
    return definition.name in {"write_file", "edit_file"}
