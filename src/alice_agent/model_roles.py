"""Thin model-backed adapters for planning, execution, and verification."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from pydantic import BaseModel, Field
from pydantic_ai import Agent, Tool
from pydantic_ai.usage import UsageLimits

from .core import Artifact, Task
from .providers import ModelProvider, ModelRequest
from .response_schemas import (
    PLANNER_RESPONSE_SCHEMA,
    VERIFIER_RESPONSE_SCHEMA,
    WORKER_RESPONSE_SCHEMA,
)
from .runtime import TaskOutput, Verification, WorkerContext
from .tools import ToolCall, ToolDefinition, ToolError, ToolExecutor, ToolPermission



class _PlannedTask(BaseModel):
    key: str
    title: str
    description: str
    acceptance_criteria: list[str]
    dependencies: list[str]


class _PlannerOutput(BaseModel):
    should_decompose: bool
    tasks: list[_PlannedTask]


class _WorkerArtifact(BaseModel):
    name: str = ""
    path: str | None = None
    content: str
    media_type: str = "text/plain"


class _WorkerOutput(BaseModel):
    result: str
    artifacts: list[_WorkerArtifact] = Field(default_factory=list)


class _VerifierOutput(BaseModel):
    accepted: bool
    reason: str



def _json_object(content: str, role: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{role} returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{role} response must be a JSON object")
    return value


class ModelDecomposer:
    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider
        self.agent_model = getattr(provider, "agent_model", None)

    def decompose(self, task: Task) -> tuple[Task, ...] | None:
        return self.decompose_with_feedback(task, ())

    def decompose_with_feedback(
        self, task: Task, previous_failures: tuple[str, ...]
    ) -> tuple[Task, ...] | None:
        request = ModelRequest(
            system_prompt=(
                "You are a task planner. Decide whether this task genuinely requires "
                "smaller independent child tasks before it can be executed. "
                "A task that produces one deliverable or can be completed directly "
                "must not be decomposed. Choose exactly one valid response state: "
                "if should_decompose is false, tasks MUST be an empty array []; "
                "if should_decompose is true, tasks MUST contain one or more "
                "necessary child tasks. Never include child tasks when "
                "should_decompose is false, and never return an empty tasks array "
                "when should_decompose is true. Do not create artificial subtasks "
                "merely to restate or divide a straightforward task. The parent "
                "task will automatically run again after all its children complete, "
                "receiving their results and artifacts; it alone produces the final "
                "deliverable requested by the user. Never create a child for writing, "
                "assembling, integrating, or delivering that final output. "
                "Each child must be a self-contained piece of supporting work: its "
                "description and acceptance criteria must include enough context and "
                "instructions for a fresh worker to complete it without seeing the "
                "parent conversation or guessing what a missing source contains. "
                "If a child genuinely needs another child's output, declare that "
                "dependency and state exactly what information it needs. Do not create "
                "a task that says to analyze or use a previous task/source unless that "
                "source is supplied through a declared dependency. "
                "For genuine ordering requirements between child tasks, express "
                "dependencies using the other children’s keys. Independent tasks "
                "must have empty dependency arrays. "
                "Create no more than six child tasks. Never create a child that produces, structures, assembles, edits, or writes the same final deliverable requested by the parent; that work belongs exclusively to the parent. " +
                "Return only JSON matching this structure: "
                '{"should_decompose": boolean, "tasks": [{"key": string, '
                '"title": string, "description": string, '
                '"acceptance_criteria": [string], "dependencies": [string]}]}. '
                "Correct any previous planning errors: " + json.dumps(previous_failures)
            ),
            user_prompt=json.dumps({
                "task_id": task.id,
                "title": task.title,
                "description": task.description,
                "acceptance_criteria": task.acceptance_criteria,
            }, ensure_ascii=False),
            response_format=PLANNER_RESPONSE_SCHEMA,
            metadata=(("role", "decomposer"),),
        )
        if self.agent_model is not None:
            agent = Agent(self.agent_model, output_type=_PlannerOutput, instructions=request.system_prompt)
            data = agent.run_sync(request.user_prompt).output.model_dump()
        else:
            data = _json_object(self.provider.generate(request).content, "Decomposer")
        should_decompose = data.get("should_decompose")
        children = data.get("tasks")
        if not isinstance(should_decompose, bool) or not isinstance(children, list):
            raise ValueError("Decomposer response has an invalid schema")
        if not should_decompose:
            if children:
                raise ValueError("Non-decomposed response must have an empty tasks array")
            return None
        if not children:
            raise ValueError("Decomposer must provide at least one child task")

        parsed = []
        keys: set[str] = set()
        for child in children:
            if not isinstance(child, dict):
                raise ValueError("Each child task must be a JSON object")
            key = child.get("key")
            title = child.get("title")
            description = child.get("description")
            criteria = child.get("acceptance_criteria")
            dependencies = child.get("dependencies")
            if (
                not isinstance(key, str) or not key.strip()
                or key.strip() in keys
                or not isinstance(title, str) or not title.strip()
                or not isinstance(description, str)
                or not isinstance(criteria, list) or not criteria
                or not all(isinstance(item, str) and item.strip() for item in criteria)
                or not isinstance(dependencies, list)
                or not all(isinstance(item, str) and item.strip() for item in dependencies)
            ):
                raise ValueError("Child task is missing valid required fields")
            keys.add(key.strip())
            parsed.append((key.strip(), child, tuple(item.strip() for item in dependencies)))

        key_set = {key for key, _, _ in parsed}
        dependency_map = {key: dependencies for key, _, dependencies in parsed}
        for key, dependencies in dependency_map.items():
            if len(set(dependencies)) != len(dependencies):
                raise ValueError(f"Child task {key} has duplicate dependencies")
            unknown = set(dependencies) - key_set
            if unknown:
                raise ValueError(f"Child task {key} has unknown dependencies: {sorted(unknown)}")
            if key in dependencies:
                raise ValueError(f"Child task {key} cannot depend on itself")

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(key: str) -> None:
            if key in visiting:
                raise ValueError("Child task dependencies contain a cycle")
            if key in visited:
                return
            visiting.add(key)
            for dependency in dependency_map[key]:
                visit(dependency)
            visiting.remove(key)
            visited.add(key)

        for key in key_set:
            visit(key)

        task_ids = {key: Task(
            objective_id=task.objective_id,
            parent_id=task.id,
            title=child["title"].strip(),
            description=child["description"].strip(),
            acceptance_criteria=tuple(item.strip() for item in child["acceptance_criteria"]),
        ).id for key, child, _ in parsed}
        return tuple(
            Task(
                id=task_ids[key],
                objective_id=task.objective_id,
                parent_id=task.id,
                title=child["title"].strip(),
                description=child["description"].strip(),
                acceptance_criteria=tuple(item.strip() for item in child["acceptance_criteria"]),
                dependencies=tuple(task_ids[item] for item in dependencies),
            )
            for key, child, dependencies in parsed
        )


class ModelWorker:
    """Execute one task, optionally using a bounded in-context tool loop."""

    def __init__(
        self,
        provider: ModelProvider,
        tool_executor: ToolExecutor | None = None,
        *,
        max_tool_calls: int = 5,
        tool_approval: Callable[[ToolDefinition, dict[str, Any]], bool] | None = None,
    ) -> None:
        if max_tool_calls < 1:
            raise ValueError("max_tool_calls must be at least one")
        self.provider = provider
        self.agent_model = getattr(provider, "agent_model", None)
        self.tool_executor = tool_executor
        self.max_tool_calls = max_tool_calls
        self.tool_approval = tool_approval

    def execute(self, context: WorkerContext) -> TaskOutput:
        task_payload = {
            "objective_id": context.objective_id,
            "task": {
                "id": context.task.id,
                "title": context.task.title,
                "description": context.task.description,
                "acceptance_criteria": context.task.acceptance_criteria,
            },
            "dependency_results": context.input_results,
            "dependency_artifacts": [
                {"name": item.name, "media_type": item.media_type,
                 "content": item.content}
                for item in context.input_artifacts
            ],
            "child_results": context.child_results,
            "child_artifacts": [
                {"name": item.name, "media_type": item.media_type,
                 "content": item.content}
                for item in context.child_artifacts
            ],
            "previous_failures": context.previous_failures,
        }
        if self.tool_executor is None:
            request = ModelRequest(
                system_prompt=(
                    "Execute the assigned task using the task description, acceptance "
                    "criteria, supplied dependency/child results, and previous failure "
                    "feedback. Correct each reported deficiency instead of repeating the "
                    "same incomplete output. Treat a design or "
                    "analysis task's stated scope as sufficient input; do not claim that "
                    "a missing source is required unless the task explicitly asks you "
                    "to analyze a source that was not supplied. Make the requested "
                    "substantive work the value of result; artifacts are optional. "
                    "Be concise and complete: normally keep result under 900 words. "
                    "Cover every acceptance criterion with concrete, useful content. "
                    "Do not repeat ideas, headings, or explanations; do not add "
                    "introductions, conclusions, or unrelated background unless "
                    "the task requires them. Stop as soon as all criteria are covered. "
                    "Ensure the JSON is complete and all strings are properly escaped. "
                    "Return only JSON in exactly this shape: "
                    "{\"result\": \"the substantive task output\", \"artifacts\": "
                    "[{\"name\": \"artifact name\", \"content\": \"full artifact content\", "
                    "\"media_type\": \"text/plain\"}]}. Each artifact must be one "
                    "complete object containing name and content; include media_type "
                    "in that same object. Never split one artifact across multiple "
                    "array items. If no artifact is needed, return an empty artifacts "
                    "array. Do not claim external actions were performed unless tools "
                    "actually performed them."
                ),
                user_prompt=json.dumps(task_payload, ensure_ascii=False),
                response_format=WORKER_RESPONSE_SCHEMA,
                metadata=(("role", "worker"),),
                options={"repeat_penalty": 1.1},
            )
            if self.agent_model is not None:
                agent = Agent(
                    self.agent_model, output_type=_WorkerOutput,
                    instructions=request.system_prompt,
                    model_settings={"extra_body": {"options": {"repeat_penalty": 1.1}}},
                )
                data = agent.run_sync(request.user_prompt).output.model_dump()
            else:
                data = _json_object(self.provider.generate(request).content, "Worker")
            return self._task_output(data, context)

        definitions = self.tool_executor.registry.definitions()
        native_tools = tuple({
            "type": "function",
            "function": {
                "name": item.name,
                "description": item.description,
                "parameters": dict(item.input_schema),
            },
        } for item in definitions)
        available_tools = [
            {
                "name": item.name,
                "description": item.description,
                "input_schema": item.input_schema,
                "permission": item.permission.value,
            }
            for item in definitions
        ]
        system_prompt = (
            "Execute the assigned task. Previous attempt failures are included "
            "in task_context.previous_failures; correct them and do not repeat a "
            "failed strategy. Use the registered tools when needed. If workspace "
            "file tools are available and the task involves a project or code, "
            "inspect existing files before creating or changing them. Reuse the "
            "existing project structure and interfaces; do not invent parallel "
            "implementations. Read a file before editing it, and make focused changes. "
            "If edit_file fails because the exact text was not found (or matched more "
            "than once), do not retry that edit or guess another large text block. "
            "Read the current file again, inspect its actual contents, then either "
            "make a small edit using a unique exact anchor from that version or use "
            "write_file to replace the complete file with a coherent version based "
            "on the contents you just read. Never send an incomplete replacement "
            "or omit the new function/method declaration. After any write, read "
            "the file back and verify syntax and the requested behavior. "
            "For any task that implements or changes code, the final response MUST "
            "include each implemented source file as a complete code-file artifact "
            "with its exact contents; after writing a file, read it back before "
            "returning. A prose claim or filename alone is not implementation evidence. "
            "The workspace is shared by tasks but your model context is not. "
            "When finished, return the final structured output with result and "
            "artifacts. Never claim a tool action succeeded unless its result says so. "
            "Tool permission approvals are controlled by the application, not by you. "
            "Do not invent tools."
        )
        if self.agent_model is not None:
            last_signature: str | None = None
            repeated_count = 0
            consecutive_tool_failures = 0
            uncertain_outcome = False

            def make_handler(definition: ToolDefinition):
                def invoke(**arguments: Any) -> dict[str, Any]:
                    nonlocal last_signature, repeated_count, consecutive_tool_failures, uncertain_outcome
                    if uncertain_outcome:
                        return {
                            "tool_name": definition.name, "success": False, "output": None,
                            "error_category": "unknown_side_effect",
                            "error_message": "A previous tool outcome is uncertain; no further tools will execute.",
                        }
                    call = ToolCall(name=definition.name, arguments=dict(arguments))
                    signature = json.dumps(
                        {"name": call.name, "arguments": call.arguments},
                        sort_keys=True, ensure_ascii=False,
                    )
                    try:
                        validated = self.tool_executor.validate(call)
                    except ToolError:
                        validated = None

                    if signature == last_signature:
                        repeated_count += 1
                        # Read-only calls are safe to repeat: the model may need to
                        # re-inspect current state after an edit or an earlier read.
                        # Repeated writes are blocked to avoid duplicate side effects.
                        if validated is None or validated.permission != ToolPermission.READ_ONLY:
                            return {
                                "tool_name": call.name, "success": False, "output": None,
                                "error_category": "RepeatedToolCall",
                                "error_message": (
                                    "This exact write/tool call was already executed. "
                                    "It was not executed again. Inspect the latest file "
                                    "contents and choose a different focused action."
                                ),
                            }
                    else:
                        repeated_count = 0
                    approved = validated is not None and (
                        validated.permission == ToolPermission.READ_ONLY
                        or (
                            self.tool_approval is not None
                            and self.tool_approval(validated, arguments) is True
                        )
                    )
                    result = self.tool_executor.execute(
                        call, approved=approved, objective_id=context.objective_id,
                        task_id=context.task.id, attempt_id=context.attempt_id,
                    )
                    last_signature = signature
                    repeated_count = 0
                    if result.error_category == "unknown_side_effect":
                        uncertain_outcome = True
                    if result.success:
                        consecutive_tool_failures = 0
                    else:
                        consecutive_tool_failures += 1
                        if consecutive_tool_failures >= 3:
                            raise RuntimeError(
                                "Worker stopped after 3 consecutive failed tool calls. "
                                "Use the reported errors and current file contents to "
                                "recover in a new attempt instead of spending the "
                                "remaining tool-call budget."
                            )
                    return {
                        "tool_name": result.tool_name,
                        "success": result.success,
                        "output": result.output,
                        "error_category": result.error_category,
                        "error_message": result.error_message,
                    }

                return invoke

            agent_tools = [
                Tool.from_schema(
                    function=make_handler(definition),
                    name=definition.name,
                    description=definition.description,
                    json_schema=dict(definition.input_schema),
                    sequential=True,
                )
                for definition in self.tool_executor.registry.definitions()
            ]
            agent = Agent(
                self.agent_model,
                output_type=_WorkerOutput,
                instructions=system_prompt,
                tools=agent_tools,
                model_settings={"extra_body": {"options": {"repeat_penalty": 1.1}}},
                retries=1,
            )
            user_prompt = json.dumps({
                "task_context": task_payload,
                "available_tools": available_tools,
            }, ensure_ascii=False)
            result = agent.run_sync(
                user_prompt,
                usage_limits=UsageLimits(tool_calls_limit=self.max_tool_calls),
            )
            if uncertain_outcome:
                raise RuntimeError(
                    "Tool outcome is uncertain; this task must be reconciled before retry"
                )
            return self._task_output(result.output.model_dump(), context)

        tool_trace: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({
                "task_context": task_payload,
                "available_tools": available_tools,
            }, ensure_ascii=False)},
        ]
        tool_calls = 0
        last_tool_call: str | None = None
        repeated_call_count = 0

        while True:
            response = self.provider.generate(ModelRequest(
                system_prompt=system_prompt,
                user_prompt=json.dumps({
                    "task_context": task_payload,
                    "available_tools": available_tools,
                    "tool_results": tool_trace,
                }, ensure_ascii=False),
                response_format="text",
                metadata=(("role", "worker"),),
                options={"repeat_penalty": 1.1},
                messages=tuple(messages),
                tools=native_tools,
            ))

            pending_calls = []
            if response.tool_calls:
                raw_calls = []
                for item in response.tool_calls:
                    raw_call = {
                        "type": "function",
                        "function": {
                            "name": item.name,
                            "arguments": item.arguments,
                        },
                    }
                    if item.call_id:
                        raw_call["id"] = item.call_id
                    raw_calls.append(raw_call)
                    pending_calls.append((item.name, item.arguments, item.call_id))
                messages.append({
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": raw_calls,
                })
            else:
                data = _json_object(response.content, "Worker")
                if data.get("type") == "final":
                    return self._task_output(data, context)
                if data.get("type") != "tool_call":
                    raise ValueError("Worker response must contain native tool calls or a final object")
                name, arguments = data.get("name"), data.get("arguments")
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    raise ValueError("Worker tool call has invalid name or arguments")
                pending_calls.append((name, arguments, None))

            for name, arguments, call_id in pending_calls:
                if tool_calls >= self.max_tool_calls:
                    raise RuntimeError("Worker exceeded the maximum number of tool calls")
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    raise ValueError("Worker tool call has invalid name or arguments")

                call = ToolCall(name=name, arguments=arguments)
                call_signature = json.dumps(
                    {"name": name, "arguments": arguments},
                    sort_keys=True, ensure_ascii=False,
                )
                if call_signature == last_tool_call:
                    if repeated_call_count >= 1:
                        raise RuntimeError(
                            f"Agent stuck: repeated tool call '{name}' with identical "
                            "arguments after corrective feedback"
                        )
                    result_data = {
                        "tool_name": name,
                        "success": False,
                        "output": None,
                        "error_category": "RepeatedToolCall",
                        "error_message": (
                            "This exact tool call was already executed consecutively. "
                            "This is the only warning: do not repeat it. Use the previous "
                            "result, choose a different action, or return the final answer."
                        ),
                    }
                    repeated_call_count += 1
                else:
                    repeated_call_count = 0
                    approved = False
                    try:
                        definition = self.tool_executor.validate(call)
                    except ToolError:
                        definition = None
                    if definition is not None:
                        approved = (
                            definition.permission == ToolPermission.READ_ONLY
                            or (
                                self.tool_approval is not None
                                and self.tool_approval(definition, arguments) is True
                            )
                        )
                    result = self.tool_executor.execute(
                        call, approved=approved, objective_id=context.objective_id,
                        task_id=context.task.id, attempt_id=context.attempt_id,
                    )
                    if result.error_category == "unknown_side_effect":
                        raise RuntimeError(
                            "Tool outcome is uncertain; this task must be reconciled before retry"
                        )
                    last_tool_call = call_signature
                    result_data = {
                        "tool_name": result.tool_name,
                        "success": result.success,
                        "output": result.output,
                        "error_category": result.error_category,
                        "error_message": result.error_message,
                    }

                tool_trace.append(result_data)
                messages.append({
                    "role": "tool",
                    "tool_name": name,
                    "content": json.dumps(result_data, ensure_ascii=False),
                })
                tool_calls += 1

    @staticmethod
    def _task_output(data: dict[str, Any], context: WorkerContext) -> TaskOutput:
        result = data.get("result")
        artifacts = data.get("artifacts", [])
        if not isinstance(result, str) or not isinstance(artifacts, list):
            raise ValueError("Worker response has an invalid schema")
        parsed_artifacts = []
        for item in artifacts:
            if not isinstance(item, dict):
                raise ValueError("Worker artifacts must be JSON objects")
            name, content = item.get("name") or item.get("path"), item.get("content")
            media_type = item.get("media_type", "text/plain")
            invalid_fields = []
            if not isinstance(name, str) or not name.strip():
                invalid_fields.append(
                    f"name/path={type(name).__name__}"
                    + (f" value={name!r}" if isinstance(name, str) else "")
                )
            if not isinstance(content, str):
                invalid_fields.append(f"content={type(content).__name__}")
            if not isinstance(media_type, str) or not media_type.strip():
                invalid_fields.append(
                    f"media_type={type(media_type).__name__}"
                    + (f" value={media_type!r}" if isinstance(media_type, str) else "")
                )
            if invalid_fields:
                raise ValueError(
                    f"Worker artifact at index {len(parsed_artifacts)} has invalid "
                    f"fields: {', '.join(invalid_fields)}; "
                    f"received keys={sorted(item.keys())}"
                )
            parsed_artifacts.append(Artifact(
                task_id=context.task.id,
                name=name.strip(),
                content=content,
                media_type=media_type,
            ))
        return TaskOutput(result=result, artifacts=tuple(parsed_artifacts))


def _requires_implementation_evidence(task: Task) -> bool:
    """Identify tasks whose acceptance requires an actual code deliverable."""
    task_text = " ".join((
        task.title, task.description, *task.acceptance_criteria
    )).casefold()
    return re.search(
        r"\b(implement|implementation|code|class|function|method|module|"
        r"source file|test file|script|program|data structure)\b",
        task_text,
    ) is not None


def _has_implementation_evidence(output: TaskOutput) -> bool:
    """Require code, not a prose claim that code was created."""
    code_pattern = re.compile(
        r"(?m)^\s*(class|def|async\s+def|function|import|from|"
        r"export|const|let|var|return|SELECT|CREATE\s+TABLE)\b"
    )
    fenced_blocks = re.findall(
        r"```[\w+-]*\s*([\s\S]*?)```", output.result
    )
    if any(code_pattern.search(block) for block in fenced_blocks):
        return True
    code_extensions = {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".rs",
        ".sh", ".sql", ".html", ".css", ".c", ".h", ".cpp", ".cs",
    }
    return any(
        artifact.content.strip()
        and artifact.name.casefold().endswith(tuple(code_extensions))
        and code_pattern.search(artifact.content)
        for artifact in output.artifacts
    )


class ModelVerifier:
    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider
        self.agent_model = getattr(provider, "agent_model", None)

    def verify(self, task: Task, output: TaskOutput) -> Verification:
        if (
            _requires_implementation_evidence(task)
            and not _has_implementation_evidence(output)
        ):
            return Verification(
                accepted=False,
                reason=(
                    "The task requires an implementation, but the worker supplied "
                    "no code. Provide the actual source in a code block or as a "
                    "code-file artifact; a prose statement that it was created "
                    "does not count as evidence."
                ),
            )
        request = ModelRequest(
            system_prompt=(
                "Verify the output strictly against the task acceptance criteria. "
                "Return only JSON: {\"accepted\": boolean, \"reason\": string}. "
                "Do not accept merely because the output claims success."
            ),
            user_prompt=json.dumps({
                "task": {
                    "title": task.title,
                    "description": task.description,
                    "acceptance_criteria": task.acceptance_criteria,
                },
                "output": output.result,
                "artifacts": [
                    {"name": item.name, "media_type": item.media_type,
                     "content": item.content}
                    for item in output.artifacts
                ],
            }, ensure_ascii=False),
            response_format=VERIFIER_RESPONSE_SCHEMA,
            metadata=(("role", "verifier"),),
        )
        if self.agent_model is not None:
            agent = Agent(self.agent_model, output_type=_VerifierOutput, instructions=request.system_prompt)
            verified = agent.run_sync(request.user_prompt).output
            accepted, reason = verified.accepted, verified.reason
        else:
            data = _json_object(self.provider.generate(request).content, "Verifier")
            accepted, reason = data.get("accepted"), data.get("reason", "")
        if not isinstance(accepted, bool) or not isinstance(reason, str):
            raise ValueError("Verifier response has an invalid schema")
        return Verification(accepted=accepted, reason=reason)
