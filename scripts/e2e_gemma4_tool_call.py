"""Minimal real-model probe for PydanticAI native Ollama tool calling.

Run from the repository root:
    python scripts/e2e_gemma4_tool_call.py

The probe asks the model to read a known workspace file and write an exact
copy through the application's real workspace tools. It fails unless both
tool handlers actually execute and the resulting file matches byte-for-byte.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from uuid import uuid4

from pydantic import BaseModel
from pydantic_ai import Agent, Tool
from pydantic_ai.usage import UsageLimits

from alice_agent.ollama import OllamaProvider
from alice_agent.tools import ToolCall, ToolExecutor, ToolPermission
from alice_agent.workspace import Workspace, approve_workspace_write, build_workspace_registry


class ProbeOutput(BaseModel):
    result: str


class ProbeJournal:
    """In-memory journal implementing the write-ahead interface for this probe."""

    def find_reusable_tool_invocation(self, task_id, tool_name, arguments):
        return None

    def start_tool_invocation(
        self, objective_id, task_id, attempt_id, tool_name, arguments
    ):
        return SimpleNamespace(id=str(uuid4()))

    def finish_tool_invocation(
        self, invocation_id, *, status, output=None,
        error_category=None, error_message=None,
    ):
        return None


def main() -> None:
    model_name = os.environ.get("ALICE_AGENT_MODEL", "gemma4:e4b")
    provider = OllamaProvider(
        model=model_name,
        base_url=os.environ.get(
            "ALICE_AGENT_OLLAMA_URL", "http://localhost:11434"
        ),
        timeout=float(os.environ.get("ALICE_AGENT_TIMEOUT", "300")),
        options={
            "temperature": 0,
            "num_ctx": int(os.environ.get("ALICE_AGENT_NUM_CTX", "8192")),
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "2048")),
        },
        keep_alive="5m",
    )

    with tempfile.TemporaryDirectory(prefix="alice-tool-probe-") as temp_dir:
        workspace = Workspace(Path(temp_dir) / "workspace")
        marker = "ALICE_NATIVE_TOOL_PROBE_7F3A"
        workspace.write_file("seed.txt", marker)

        executor = ToolExecutor(
            build_workspace_registry(workspace), journal=ProbeJournal()
        )
        executed: list[str] = []

        def make_handler(definition):
            def invoke(**arguments):
                executed.append(definition.name)
                validated = executor.validate(
                    ToolCall(name=definition.name, arguments=dict(arguments))
                )
                approved = (
                    validated.permission == ToolPermission.READ_ONLY
                    or approve_workspace_write(validated, arguments)
                )
                result = executor.execute(
                    ToolCall(name=definition.name, arguments=dict(arguments)),
                    approved=approved,
                    objective_id="probe-objective",
                    task_id="probe-task",
                    attempt_id="probe-attempt",
                )
                return {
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
            for definition in executor.registry.definitions()
        ]

        agent = Agent(
            provider.agent_model,
            output_type=ProbeOutput,
            instructions=(
                "You are testing tool execution. You MUST use read_file to read "
                "seed.txt, then MUST use write_file to create result.txt containing "
                "the exact text read from seed.txt. Do not guess or recreate the "
                "text from memory. Do not return until both tool calls have "
                "succeeded. Then give a one-sentence result."
            ),
            tools=agent_tools,
            model_settings={
                "extra_body": {
                    "options": {"repeat_penalty": 1.1}
                }
            },
            retries=1,
        )

        response = agent.run_sync(
            "Read seed.txt and write its exact contents to result.txt.",
            usage_limits=UsageLimits(tool_calls_limit=5),
        )

        actual = workspace.read_file("result.txt") if "result.txt" in workspace.list_files() else None
        print(f"Model: {model_name}")
        print(f"Executed tools: {executed}")
        print(f"Model result: {response.output.result}")
        print(f"Written content: {actual!r}")

        if "read_file" not in executed or "write_file" not in executed:
            raise SystemExit("FAIL: the model did not execute both required tools")
        if actual != marker:
            raise SystemExit("FAIL: result.txt does not exactly match seed.txt")

        print("PASS: native Ollama tool calls, PydanticAI dispatch, and workspace execution all worked.")


if __name__ == "__main__":
    main()
