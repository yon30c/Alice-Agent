"""Small, explicit tool registry and guarded execution boundary.

Tool calls are data. Only registered Python callables execute, arguments are
validated before invocation, and non-read-only tools require explicit approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import json
from typing import Any, Callable, Mapping, Protocol


class ToolPermission(StrEnum):
    READ_ONLY = "read_only"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: Callable[[dict[str, Any]], Any]
    permission: ToolPermission = ToolPermission.READ_ONLY
    requires_journal: bool = True


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    tool_name: str
    success: bool
    output: Any = None
    error_category: str | None = None
    error_message: str | None = None
    action_id: str | None = None
    replayed: bool = False

    def to_observation(self) -> dict[str, Any]:
        """Return the stable, model-visible observation for this action."""
        return {
            "type": "observation",
            "action_id": self.action_id,
            "tool_name": self.tool_name,
            "status": (
                "unknown" if self.error_category == "unknown_side_effect"
                else "succeeded" if self.success else "failed"
            ),
            # Keep the legacy boolean while consumers migrate to status.
            "success": self.success,
            "output": self.output,
            "error_category": self.error_category,
            "error_message": self.error_message,
            "replayed": self.replayed,
        }


class UncertainToolOutcome(RuntimeError):
    """A handler may have changed the outside world but its outcome is uncertain."""


class ToolError(ValueError):
    """Raised when a proposed tool call is invalid or not permitted."""


def _validate_schema_definition(schema: Mapping[str, Any]) -> None:
    if schema.get("type") != "object":
        raise ValueError("Tool input schema must have type 'object'")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise ValueError("Tool schema properties and required must be valid")
    if not all(isinstance(key, str) for key in properties):
        raise ValueError("Tool schema property names must be strings")
    if not all(isinstance(key, str) and key in properties for key in required):
        raise ValueError("Tool schema required entries must name declared properties")
    supported = {"string", "integer", "number", "boolean", "object", "array", "null"}
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        raise ValueError("Tool schema additionalProperties must be boolean")
    for name, definition in properties.items():
        if not isinstance(definition, dict) or definition.get("type") not in supported:
            raise ValueError(f"Unsupported schema for property: {name}")
        if "enum" in definition and not isinstance(definition["enum"], list):
            raise ValueError(f"Tool schema enum must be a list for property: {name}")


def _validate_value(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "null":
        return value is None
    return False


class ToolRegistry:
    """In-memory registry of explicitly trusted tool implementations."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        if not isinstance(definition.name, str) or not definition.name or not definition.name.replace("_", "").isalnum():
            raise ValueError("Tool name must contain only letters, digits, and underscores")
        if not isinstance(definition.description, str) or not definition.description.strip():
            raise ValueError("Tool description cannot be empty")
        if not isinstance(definition.permission, ToolPermission):
            raise ValueError("Tool permission must be a ToolPermission value")
        if not isinstance(definition.input_schema, Mapping):
            raise ValueError("Tool input schema must be a mapping")
        if definition.name in self._tools:
            raise ValueError(f"Tool already registered: {definition.name}")
        if not callable(definition.handler):
            raise ValueError("Tool handler must be callable")
        _validate_schema_definition(definition.input_schema)
        self._tools[definition.name] = definition

    def get(self, name: str) -> ToolDefinition:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool: {name}") from exc

    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(self._tools.values())


class ActionJournal(Protocol):
    def find_reusable_tool_invocation(
        self, task_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> Any: ...
    def start_tool_invocation(
        self, objective_id: str, task_id: str, attempt_id: str,
        tool_name: str, arguments: dict[str, Any],
    ) -> Any: ...
    def finish_tool_invocation(
        self, invocation_id: str, *, status: str, output: Any = None,
        error_category: str | None = None, error_message: str | None = None,
    ) -> None: ...


class ToolExecutor:
    """Validate and invoke one registered tool; never retries side effects."""

    def __init__(
        self, registry: ToolRegistry, journal: ActionJournal | None = None
    ) -> None:
        self.registry = registry
        self.journal = journal

    def execute(
        self, call: ToolCall, *, approved: bool = False,
        objective_id: str | None = None, task_id: str | None = None,
        attempt_id: str | None = None,
    ) -> ToolResult:
        invocation_id: str | None = None
        try:
            definition = self.validate(call)
            if definition.permission != ToolPermission.READ_ONLY and approved is not True:
                raise ToolError(
                    f"Tool '{call.name}' requires explicit approval "
                    f"for permission '{definition.permission.value}'"
                )
            if (
                definition.permission != ToolPermission.READ_ONLY
                and definition.requires_journal and self.journal is None
            ):
                raise ToolError("This write/destructive tool requires a durable action journal")
            invocation = None
            if self.journal is not None and definition.permission != ToolPermission.READ_ONLY:
                reusable = self.journal.find_reusable_tool_invocation(
                    task_id or "", call.name, call.arguments
                )
                if reusable is not None:
                    return ToolResult(
                        tool_name=call.name, success=True,
                        output=json.loads(reusable.output) if reusable.output is not None else None,
                        action_id=reusable.id, replayed=True,
                    )
            if (
                self.journal is not None
                and definition.permission != ToolPermission.READ_ONLY
            ):
                if not all((objective_id, task_id, attempt_id)):
                    raise ToolError("Durable journal requires objective, task, and attempt IDs")
                invocation = self.journal.start_tool_invocation(
                    objective_id, task_id, attempt_id, call.name, call.arguments
                )
                invocation_id = invocation.id
            try:
                output = definition.handler(dict(call.arguments))
            except Exception as exc:
                if isinstance(exc, ToolError):
                    if invocation is not None:
                        try:
                            self.journal.finish_tool_invocation(
                                invocation.id, status="failed",
                                error_category=type(exc).__name__,
                                error_message=str(exc).strip()[:1000],
                            )
                        except Exception:
                            pass
                    raise
                if definition.permission != ToolPermission.READ_ONLY:
                    if invocation is not None:
                        try:
                            self.journal.finish_tool_invocation(
                                invocation.id, status="unknown",
                                error_category=type(exc).__name__,
                                error_message=(
                                    f"{type(exc).__name__}: {str(exc).strip()}"[:1000]
                                    or type(exc).__name__
                                ),
                            )
                        except Exception:
                            pass
                    raise UncertainToolOutcome(
                        "Tool handler failed after invocation began; external effect may have occurred"
                    ) from exc
                raise
            try:
                json.dumps(output, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                if definition.permission != ToolPermission.READ_ONLY:
                    if invocation is not None:
                        try:
                            self.journal.finish_tool_invocation(
                                invocation.id, status="unknown",
                                error_category=type(exc).__name__,
                                error_message="Handler returned a non-serializable result; side effect may have occurred",
                            )
                        except Exception:
                            pass
                    raise UncertainToolOutcome(
                        "Tool output could not be recorded safely; external effect may have occurred"
                    ) from exc
                raise
            if invocation is not None:
                try:
                    self.journal.finish_tool_invocation(
                        invocation.id, status="succeeded", output=output
                    )
                except Exception as exc:
                    raise UncertainToolOutcome(
                        "Tool completed but its outcome could not be journaled"
                    ) from exc
            return ToolResult(
                tool_name=call.name, success=True, output=output,
                action_id=invocation_id,
            )
        except Exception as exc:
            return ToolResult(
                tool_name=call.name,
                success=False,
                error_category=(
                    "unknown_side_effect" if isinstance(exc, UncertainToolOutcome)
                    else type(exc).__name__
                ),
                error_message=str(exc).strip()[:1000] or type(exc).__name__,
                action_id=invocation_id,
            )

    def validate(self, call: ToolCall) -> ToolDefinition:
        """Resolve a registered tool and validate its arguments without running it."""
        definition = self.registry.get(call.name)
        self._validate_arguments(definition, call.arguments)
        return definition

    @staticmethod
    def _validate_arguments(
        definition: ToolDefinition, arguments: dict[str, Any]
    ) -> None:
        if not isinstance(arguments, dict) or not all(
            isinstance(name, str) for name in arguments
        ):
            raise ToolError("Tool arguments must be a JSON object with string keys")
        schema = definition.input_schema
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        missing = set(required) - arguments.keys()
        if missing:
            raise ToolError(f"Missing required arguments: {sorted(missing)}")
        if schema.get("additionalProperties", False) is False:
            extra = arguments.keys() - properties.keys()
            if extra:
                raise ToolError(f"Unexpected arguments: {sorted(extra)}")
        for name, value in arguments.items():
            if name not in properties:
                continue
            expected = properties[name]["type"]
            if not _validate_value(value, expected):
                raise ToolError(
                    f"Argument '{name}' must have type '{expected}'"
                )
            if "enum" in properties[name] and value not in properties[name]["enum"]:
                raise ToolError(f"Argument '{name}' is not an allowed value")
