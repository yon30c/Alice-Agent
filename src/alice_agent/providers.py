"""Stateless model-provider contract shared by independent agent roles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Protocol


@dataclass(frozen=True)
class ModelRequest:
    system_prompt: str
    user_prompt: str
    response_format: str | Mapping[str, object] = "text"
    metadata: tuple[tuple[str, str], ...] = ()
    options: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelResponse:
    content: str
    metadata: tuple[tuple[str, str], ...] = ()


class ModelProvider(Protocol):
    """A single generation call; providers must not retain chat history."""

    def generate(self, request: ModelRequest) -> ModelResponse: ...
