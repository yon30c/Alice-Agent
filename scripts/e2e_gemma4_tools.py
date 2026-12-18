"""Real Gemma 4 E4B Worker tool-loop E2E using a harmless read-only calculator.

Usage:
  python scripts/e2e_gemma4_tools.py

The model must call the registered add tool, use its result, and return a
verified final answer. No external side effects are available to this test.
"""
import json
import os
import tempfile
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.model_roles import ModelVerifier, ModelWorker
from alice_agent.ollama import OllamaProvider
from alice_agent.runtime import SequentialRunner
from alice_agent.tools import ToolDefinition, ToolExecutor, ToolPermission, ToolRegistry


class LoggingProvider:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        print(
            "\n========== GEMMA WORKER GENERATION START =========="
            f"\nMetadata: {request.metadata}"
            f"\nPrompt characters: {len(request.user_prompt)}",
            flush=True,
        )
        response = self.provider.generate(request)
        print(
            "========== GEMMA WORKER GENERATION FINISHED =========="
            f"\nResponse characters: {len(response.content)}"
            f"\nResponse metadata: {dict(response.metadata)}\n",
            flush=True,
        )
        return response


def main():
    calls = []

    def add(arguments):
        total = arguments["left"] + arguments["right"]
        calls.append((arguments["left"], arguments["right"], total))
        return {"sum": total}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="add",
        description="Add two integers and return their sum.",
        input_schema={
            "type": "object",
            "properties": {
                "left": {"type": "integer"},
                "right": {"type": "integer"},
            },
            "required": ["left", "right"],
            "additionalProperties": False,
        },
        handler=add,
        permission=ToolPermission.READ_ONLY,
    ))

    provider = OllamaProvider(
        model=os.environ.get("ALICE_AGENT_MODEL", "gemma4:e4b"),
        base_url=os.environ.get("ALICE_AGENT_OLLAMA_URL", "http://localhost:11434"),
        timeout=300,
        options={
            "temperature": 0,
            "num_ctx": int(os.environ.get("ALICE_AGENT_NUM_CTX", "16384")),
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "2048")),
        },
        keep_alive="5m",
    )

    objective = Objective(
        title="Gemma 4 E4B Worker tool-loop E2E",
        description="Verify that the model can call a registered read-only tool and use its result.",
    )
    task = Task(
        objective_id=objective.id,
        title="Calculate using the registered add tool",
        description=(
            "You must use the registered add tool to calculate 19 + 23. "
            "Do not calculate it mentally or guess. After receiving the tool "
            "result, explain the sum in one short sentence."
        ),
        acceptance_criteria=(
            "The add tool is invoked with left=19 and right=23.",
            "The final result correctly reports that the sum is 42.",
        ),
    )

    with tempfile.TemporaryDirectory(prefix="alice-agent-gemma-tools-") as directory:
        store = SQLiteStore(Path(directory) / "e2e.sqlite3")
        store.create_objective(objective, [task])
        worker = ModelWorker(
            LoggingProvider(provider),
            ToolExecutor(registry),
            max_tool_calls=3,
        )
        runner = SequentialRunner(
            store=store,
            worker=worker,
            verifier=ModelVerifier(provider),
            max_attempts=1,
        )
        completed = runner.run_ready(objective.id)
        result = store.get_result(task.id)
        status = store.get_task_statuses(objective.id)[task.id]

    print("\n========== TOOL E2E RESULT ==========")
    print(f"Task status: {status.value}")
    print(f"Completed tasks: {completed}")
    print(f"Tool invocations: {calls}")
    print(f"Final result: {result}")

    if status != TaskStatus.COMPLETED or completed != 1:
        raise SystemExit("FAILED: task did not pass worker verification")
    if calls != [(19, 23, 42)]:
        raise SystemExit("FAILED: model did not invoke add exactly once with expected arguments")
    if not result or "42" not in result:
        raise SystemExit("FAILED: final answer did not use the expected tool result")

    print("\nGEMMA 4 E4B WORKER TOOL E2E PASSED")


if __name__ == "__main__":
    main()
