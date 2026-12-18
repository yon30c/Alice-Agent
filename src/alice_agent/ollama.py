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
        """Bridge PydanticAI Agents to Ollama's native /api/chat protocol."""
        if self._agent_model is None:
            from pydantic_ai.messages import (
                ModelRequest as AgentModelRequest,
                ModelResponse as AgentModelResponse,
                InstructionPart,
                RetryFeedbackPart,
                RetryPromptPart,
                SystemPromptPart,
                TextPart,
                ToolCallPart,
                ToolReturnPart,
                UserPromptPart,
            )
            from pydantic_ai.models.function import FunctionModel
            from pydantic_ai.usage import RequestUsage

            def request(messages, info):
                native_messages: list[dict[str, object]] = []
                for message in messages:
                    if isinstance(message, AgentModelRequest):
                        for part in message.parts:
                            if isinstance(part, (SystemPromptPart, InstructionPart)):
                                native_messages.append({"role": "system", "content": part.content})
                            elif isinstance(part, UserPromptPart):
                                prompt = part.content
                                native_messages.append({
                                    "role": "user",
                                    "content": prompt if isinstance(prompt, str) else json.dumps(prompt, ensure_ascii=False, default=str),
                                })
                            elif isinstance(part, ToolReturnPart):
                                returned = part.content
                                native_messages.append({
                                    "role": "tool",
                                    "tool_name": part.tool_name,
                                    "content": returned if isinstance(returned, str) else json.dumps(returned, ensure_ascii=False, default=str),
                                })
                            elif isinstance(part, (RetryFeedbackPart, RetryPromptPart)):
                                feedback = part.content
                                native_messages.append({
                                    "role": "user",
                                    "content": feedback if isinstance(feedback, str) else json.dumps(feedback, ensure_ascii=False, default=str),
                                })
                    elif isinstance(message, AgentModelResponse):
                        assistant: dict[str, object] = {"role": "assistant", "content": ""}
                        text_parts = [part.content for part in message.parts if isinstance(part, TextPart)]
                        if text_parts:
                            assistant["content"] = "".join(text_parts)
                        calls = []
                        for part in message.parts:
                            if isinstance(part, ToolCallPart):
                                arguments = part.args
                                if isinstance(arguments, str):
                                    arguments = json.loads(arguments)
                                calls.append({
                                    "id": part.tool_call_id,
                                    "function": {
                                        "name": part.tool_name,
                                        "arguments": arguments or {},
                                    },
                                })
                        if calls:
                            assistant["tool_calls"] = calls
                        native_messages.append(assistant)

                if info.instructions and not any(
                    info.instructions in str(message.get("content", ""))
                    for message in native_messages
                    if message.get("role") == "system"
                ):
                    native_messages.insert(0, {"role": "system", "content": info.instructions})

                params = info.model_request_parameters
                native_tools = []
                for definition in (*info.function_tools, *info.output_tools):
                    native_tools.append({
                        "type": "function",
                        "function": {
                            "name": definition.name,
                            "description": definition.description or "",
                            "parameters": dict(definition.parameters_json_schema),
                        },
                    })

                response_format: str | Mapping[str, object] = "text"
                if params.output_mode == "native" and params.output_object is not None:
                    response_format = dict(params.output_object.json_schema)

                request_options: dict[str, object] = {}
                settings = info.model_settings or {}
                for key in (
                    "temperature", "top_p", "top_k", "seed", "repeat_penalty",
                    "repeat_last_n", "num_ctx", "num_predict", "num_batch",
                    "num_gpu", "num_keep",
                ):
                    if key in settings:
                        request_options[key] = settings[key]
                if "max_tokens" in settings:
                    request_options["num_predict"] = settings["max_tokens"]
                if "stop_sequences" in settings:
                    request_options["stop"] = settings["stop_sequences"]
                extra_body = settings.get("extra_body")
                if isinstance(extra_body, Mapping):
                    extra_options = extra_body.get("options")
                    if isinstance(extra_options, Mapping):
                        request_options.update(extra_options)

                response = self.generate(ModelRequest(
                    system_prompt="",
                    user_prompt="",
                    response_format=response_format,
                    options=request_options,
                    messages=tuple(native_messages),
                    tools=tuple(native_tools),
                ))

                parts = []
                if response.content:
                    parts.append(TextPart(response.content))
                for call in response.tool_calls:
                    call_kwargs = {
                        "tool_name": call.name,
                        "args": call.arguments,
                    }
                    if call.call_id:
                        call_kwargs["tool_call_id"] = call.call_id
                    parts.append(ToolCallPart(**call_kwargs))

                metadata = dict(response.metadata)
                usage = RequestUsage(
                    input_tokens=int(metadata.get("prompt_eval_count", 0)),
                    output_tokens=int(metadata.get("eval_count", 0)),
                )
                return AgentModelResponse(
                    parts=parts,
                    usage=usage,
                    model_name=self.model,
                )

            self._agent_model = FunctionModel(request, model_name=self.model)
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
