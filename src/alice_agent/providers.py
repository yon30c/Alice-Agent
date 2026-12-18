"""Stateless model-provider contract shared by independent agent roles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol


@dataclass(frozen=True)
class ModelToolCall:
    name: str
    arguments: dict[str, Any]
    call_id: str | None = None


@dataclass(frozen=True)
class ModelRequest:
    system_prompt: str
    user_prompt: str
    response_format: str | Mapping[str, object] = "text"
    metadata: tuple[tuple[str, str], ...] = ()
    options: Mapping[str, object] = field(default_factory=dict)
    messages: tuple[Mapping[str, Any], ...] = ()
    tools: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class ModelResponse:
    content: str
    metadata: tuple[tuple[str, str], ...] = ()
    tool_calls: tuple[ModelToolCall, ...] = ()


class ModelProvider(Protocol):
    """A single generation call; providers must not retain chat history."""

    def generate(self, request: ModelRequest) -> ModelResponse: ...
