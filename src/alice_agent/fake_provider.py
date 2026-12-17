"""Deterministic provider for tests and local runtime development."""

from __future__ import annotations

from collections import deque
from typing import Iterable

from .providers import ModelRequest, ModelResponse


class FakeModelProvider:
    """Return queued responses and retain requests for assertions.

    The provider deliberately has no conversation/session API. Every call is
    evaluated only from the request supplied to generate().
    """

    def __init__(self, responses: Iterable[str | ModelResponse] = ()) -> None:
        self._responses = deque(responses)
        self.requests: list[ModelRequest] = []

    def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if not self._responses:
            raise RuntimeError("FakeModelProvider has no queued response")
        response = self._responses.popleft()
        return response if isinstance(response, ModelResponse) else ModelResponse(response)

    @property
    def remaining_responses(self) -> int:
        return len(self._responses)
