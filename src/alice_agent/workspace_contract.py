"""Replaceable workspace contract inspired by OpenHands' BaseWorkspace.

The orchestration and tool-safety layers depend on this interface, not on a
particular filesystem or execution backend. Implementations may be local or
isolated; the interface itself does not imply sandboxing.
"""

from __future__ import annotations

from typing import Any, Protocol


class WorkspaceBackend(Protocol):
    """Filesystem operations available to a task worker."""

    def list_files(self, directory: str = ".") -> list[str]: ...

    def read_file(self, path: str) -> str: ...

    def search_files(
        self, query: str, directory: str = "."
    ) -> list[dict[str, Any]]: ...

    def write_file(self, path: str, content: str) -> dict[str, Any]: ...

    def edit_file(
        self, path: str, old_text: str, new_text: str
    ) -> dict[str, Any]: ...
