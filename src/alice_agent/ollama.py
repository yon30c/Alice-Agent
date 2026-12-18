"""Ollama model configuration with a legacy stateless /api/chat adapter."""

from __future__ import annotations

import json
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .providers import ModelRequest, ModelResponse, ModelToolCall


class OllamaProvider:
    """Configure a fresh PydanticAI Ollama model; retain generate() for test fakes."""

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
        self._agent_model = None

    @property
    def agent_model(self):
        """Build the PydanticAI Ollama model using the proven OpenAI-compatible endpoint."""
        if self._agent_model is None:
            from pydantic_ai.models.ollama import OllamaModel
            from pydantic_ai.providers.ollama import OllamaProvider as PydanticOllamaProvider

            options = dict(self.options)
            options.setdefault("repeat_penalty", 1.1)
            max_tokens = options.pop("num_predict", None)
            extra_body: dict[str, object] = {}
            if options:
                extra_body["options"] = options
            if self.keep_alive is not None:
                extra_body["keep_alive"] = self.keep_alive
            settings: dict[str, object] = {"timeout": self.timeout}
            if max_tokens is not None:
                settings["max_tokens"] = max_tokens
            if extra_body:
                settings["extra_body"] = extra_body
            api_base = self.base_url if self.base_url.endswith("/v1") else f"{self.base_url}/v1"
            self._agent_model = OllamaModel(
                self.model,
                provider=PydanticOllamaProvider(base_url=api_base),
                settings=settings,
            )
        return self._agent_model

    def generate(self, request: ModelRequest) -> ModelResponse:
        messages = (
            [dict(message) for message in request.messages]
            if request.messages
            else [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ]
        )
        payload: dict[str, object] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": True,
        }
        if request.tools:
            payload["tools"] = [dict(tool) for tool in request.tools]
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
            f"{self.base_url}/api/chat",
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
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, dict) or not isinstance(message.get("content", ""), str):
            raise RuntimeError("Ollama response is missing its message content")

        raw_calls = message.get("tool_calls", [])
        if not isinstance(raw_calls, list):
            raise RuntimeError("Ollama returned invalid tool calls")
        tool_calls = []
        for item in raw_calls:
            function = item.get("function") if isinstance(item, dict) else None
            if not isinstance(function, dict):
                raise RuntimeError("Ollama returned a malformed tool call")
            name, arguments = function.get("name"), function.get("arguments")
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise RuntimeError("Ollama returned invalid tool-call arguments")
            tool_calls.append(ModelToolCall(
                name=name,
                arguments=arguments,
                call_id=item.get("id") if isinstance(item.get("id"), str) else None,
            ))

        metadata = tuple(
            (key, str(data[key]))
            for key in (
                "model", "total_duration", "load_duration",
                "prompt_eval_count", "eval_count", "done_reason",
            )
            if key in data
        )
        return ModelResponse(
            content=message.get("content", ""),
            metadata=metadata,
            tool_calls=tuple(tool_calls),
        )
