"""Deterministic tools for exercising the tool boundary without side effects."""

from __future__ import annotations

from typing import Any

from .tools import (
    ToolDefinition,
    ToolPermission,
    ToolRegistry,
)


def build_fake_tool_registry() -> tuple[ToolRegistry, dict[str, Any]]:
    """Build pure fake tools plus one in-memory write tool for approval tests."""
    registry = ToolRegistry()
    state: dict[str, Any] = {}

    registry.register(ToolDefinition(
        name="echo",
        description="Return the supplied text unchanged.",
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
        handler=lambda arguments: {"text": arguments["text"]},
    ))
    registry.register(ToolDefinition(
        name="add",
        description="Add two integers.",
        input_schema={
            "type": "object",
            "properties": {
                "left": {"type": "integer"},
                "right": {"type": "integer"},
            },
            "required": ["left", "right"],
            "additionalProperties": False,
        },
        handler=lambda arguments: {
            "sum": arguments["left"] + arguments["right"]
        },
    ))

    def remember(arguments: dict[str, Any]) -> dict[str, Any]:
        state[arguments["key"]] = arguments["value"]
        return {"stored": True, "key": arguments["key"]}

    registry.register(ToolDefinition(
        name="remember",
        description="Store a value in the in-memory fake state.",
        input_schema={
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["key", "value"],
            "additionalProperties": False,
        },
        handler=remember,
        permission=ToolPermission.WRITE,
        requires_journal=False,
    ))
    return registry, state
