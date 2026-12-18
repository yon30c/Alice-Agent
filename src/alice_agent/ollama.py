"""Stateless Ollama adapter using only Python's standard library."""

from __future__ import annotations

import json
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .providers import ModelRequest, ModelResponse


class OllamaProvider:
    """Generate one response per request through Ollama's /api/generate endpoint.

    No chat/session identifier or previous messages are sent. Context is limited
    to the system and user prompts in the current ModelRequest.
    """

    def __init__(
        self,
        model: str,
        *,
        base_url: str = "http://localhost:11434",
        timeout: float = 120.0,
        options: Mapping[str, object] | None = None,
        keep_alive: str | int | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError("Ollama model name cannot be empty")
        if timeout <= 0:
            raise ValueError("Ollama timeout must be greater than zero")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.options = dict(options or {})
        self.keep_alive = keep_alive

    def generate(self, request: ModelRequest) -> ModelResponse:
        payload: dict[str, object] = {
            "model": self.model,
            "system": request.system_prompt,
            "prompt": request.user_prompt,
            "stream": False,
            "think": False,
        }
        if request.response_format == "json":
            payload["format"] = "json"
        elif request.response_format == "text":
            pass
        elif isinstance(request.response_format, Mapping):
            payload["format"] = dict(request.response_format)
        else:
            raise ValueError(
                f"Unsupported response format: {request.response_format}"
            )
        options = dict(self.options)
        options.update(request.options)
        if options:
            payload["options"] = options
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive

        body = json.dumps(payload).encode("utf-8")
        http_request = Request(
            f"{self.base_url}/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urlopen(http_request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Ollama returned HTTP {exc.code}: {detail[:500]}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"Could not reach Ollama: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Ollama returned invalid JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("response"), str):
            raise RuntimeError("Ollama response is missing its text content")

        metadata = tuple(
            (key, str(data[key]))
            for key in (
                "model", "total_duration", "load_duration",
                "prompt_eval_count", "eval_count", "done_reason",
            )
            if key in data
        )
        return ModelResponse(content=data["response"], metadata=metadata)
