"""Thin model-backed adapters for planning, execution, and verification."""

from __future__ import annotations

import json
from typing import Any

from .core import Artifact, Task
from .providers import ModelProvider, ModelRequest
from .runtime import TaskOutput, Verification, WorkerContext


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

    def decompose(self, task: Task) -> tuple[Task, ...] | None:
        return self.decompose_with_feedback(task, ())

    def decompose_with_feedback(
        self, task: Task, previous_failures: tuple[str, ...]
    ) -> tuple[Task, ...] | None:
        request = ModelRequest(
            system_prompt=(
                "You are a task planner. Decide whether this task needs smaller "
                "independent child tasks. Return only JSON: "
                '{"should_decompose": boolean, "tasks": [{"title": string, '
                '"description": string, "acceptance_criteria": [string]}]}. '
                "If no decomposition is needed, use false and an empty tasks array. "
                "Correct any previous planning errors: " + json.dumps(previous_failures)
            ),
            user_prompt=json.dumps({
                "task_id": task.id,
                "title": task.title,
                "description": task.description,
                "acceptance_criteria": task.acceptance_criteria,
            }, ensure_ascii=False),
            response_format="json",
            metadata=(("role", "decomposer"),),
        )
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

        result = []
        for child in children:
            if not isinstance(child, dict):
                raise ValueError("Each child task must be a JSON object")
            title = child.get("title")
            description = child.get("description")
            criteria = child.get("acceptance_criteria")
            if (
                not isinstance(title, str) or not title.strip()
                or not isinstance(description, str)
                or not isinstance(criteria, list) or not criteria
                or not all(isinstance(item, str) and item.strip() for item in criteria)
            ):
                raise ValueError("Child task is missing valid required fields")
            result.append(Task(
                objective_id=task.objective_id,
                parent_id=task.id,
                title=title.strip(),
                description=description.strip(),
                acceptance_criteria=tuple(item.strip() for item in criteria),
            ))
        return tuple(result)


class ModelWorker:
    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider

    def execute(self, context: WorkerContext) -> TaskOutput:
        request = ModelRequest(
            system_prompt=(
                "Execute the assigned task using only the supplied information. "
                "Return only JSON: {\"result\": string, \"artifacts\": "
                "[{\"name\": string, \"content\": string, "
                "\"media_type\": string}]}. Do not claim external actions "
                "were performed unless tools actually performed them."
            ),
            user_prompt=json.dumps({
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
            }, ensure_ascii=False),
            response_format="json",
            metadata=(("role", "worker"),),
        )
        data = _json_object(self.provider.generate(request).content, "Worker")
        result = data.get("result")
        artifacts = data.get("artifacts", [])
        if not isinstance(result, str) or not isinstance(artifacts, list):
            raise ValueError("Worker response has an invalid schema")
        parsed_artifacts = []
        for item in artifacts:
            if not isinstance(item, dict):
                raise ValueError("Worker artifacts must be JSON objects")
            name, content = item.get("name"), item.get("content")
            media_type = item.get("media_type", "text/plain")
            if (
                not isinstance(name, str) or not name.strip()
                or not isinstance(content, str)
                or not isinstance(media_type, str)
            ):
                raise ValueError("Worker artifact has invalid fields")
            parsed_artifacts.append(Artifact(
                task_id=context.task.id,
                name=name.strip(),
                content=content,
                media_type=media_type,
            ))
        return TaskOutput(result=result, artifacts=tuple(parsed_artifacts))


class ModelVerifier:
    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider

    def verify(self, task: Task, output: TaskOutput) -> Verification:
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
            response_format="json",
            metadata=(("role", "verifier"),),
        )
        data = _json_object(self.provider.generate(request).content, "Verifier")
        accepted, reason = data.get("accepted"), data.get("reason", "")
        if not isinstance(accepted, bool) or not isinstance(reason, str):
            raise ValueError("Verifier response has an invalid schema")
        return Verification(accepted=accepted, reason=reason)
