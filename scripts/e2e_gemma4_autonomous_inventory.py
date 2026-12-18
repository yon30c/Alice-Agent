"""Autonomous recursive inventory-project E2E using a real local model.

No planner guidance is injected: the model receives the normal Agent prompts.
The run checks recursive decomposition, dependency scheduling, fresh worker
contexts, parent assembly, durable artifacts, and Python syntax.

Run: python scripts/e2e_gemma4_autonomous_inventory.py
Optional: ALICE_AGENT_MODEL, ALICE_AGENT_OLLAMA_URL, ALICE_AGENT_NUM_CTX,
ALICE_AGENT_NUM_PREDICT, ALICE_AGENT_E2E_OUTPUT_DIR.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import time

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.model_roles import ModelDecomposer, ModelVerifier, ModelWorker
from alice_agent.ollama import OllamaProvider
from alice_agent.runtime import SequentialRunner
from alice_agent.tools import ToolExecutor
from alice_agent.workspace import Workspace, approve_workspace_write, build_workspace_registry


class LoggingProvider:
    def __init__(self, provider):
        self.provider = provider
        self.calls = {"decomposer": 0, "worker": 0, "verifier": 0}

    @property
    def agent_model(self):
        return self.provider.agent_model

    def generate(self, request):

        role = dict(request.metadata).get("role", "model")
        self.calls[role] = self.calls.get(role, 0) + 1
        print(
            f"\n========== GEMMA {role.upper()} #{self.calls[role]} START =========="
            f"\nPrompt characters: {len(request.user_prompt)}",
            flush=True,
        )
        response = self.provider.generate(request)
        print(
            f"========== GEMMA {role.upper()} FINISHED =========="
            f"\nResponse: {response.content}"
            f"\nMetadata: {dict(response.metadata)}",
            flush=True,
        )
        return response


class RecordingWorker:
    def __init__(self, worker):
        self.worker = worker
        self.contexts = []

    def execute(self, context):
        self.contexts.append(context)
        print(
            f"\nWORKER TASK: {context.task.title}"
            f"\nTASK ID: {context.task.id}"
            f"\nDEPENDENCY RESULTS: {[task_id for task_id, _ in context.input_results]}"
            f"\nDEPENDENCY ARTIFACTS: {[a.name for a in context.input_artifacts]}"
            f"\nCHILD RESULTS: {[task_id for task_id, _ in context.child_results]}"
            f"\nCHILD ARTIFACTS: {[a.name for a in context.child_artifacts]}",
            flush=True,
        )
        return self.worker.execute(context)


def task_depth(task, by_id):
    depth = 0
    parent_id = task.parent_id
    while parent_id is not None:
        depth += 1
        parent = by_id.get(parent_id)
        if parent is None:
            raise RuntimeError(f"Missing parent task {parent_id}")
        parent_id = parent.parent_id
    return depth


def main():
    model = os.environ.get("ALICE_AGENT_MODEL", "gemma4:e4b")
    provider = OllamaProvider(
        model=model,
        base_url=os.environ.get("ALICE_AGENT_OLLAMA_URL", "http://localhost:11434"),
        timeout=600,
        options={
            "temperature": 0,
            "num_ctx": int(os.environ.get("ALICE_AGENT_NUM_CTX", "16384")),
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "6144")),
        },
        keep_alive="5m",
    )
    logged = LoggingProvider(provider)

    objective = Objective(
        title="Build a small but usable bookstore inventory system",
        description=(
            "Create a working, maintainable inventory-management solution for a "
            "small independent bookstore. It must support a catalog of books with "
            "unique identifiers, title, author, price and stock quantity; adding "
            "and updating books; receiving stock; recording sales without allowing "
            "negative stock; searching the catalog; listing low-stock items; and "
            "saving/loading inventory data so it survives a restart. Include clear "
            "validation and useful error handling. Provide a command-line interface "
            "or an equally simple user interface, realistic sample data, and "
            "automated tests for normal cases and important failure cases. The final "
            "deliverable must be a self-contained Python standard-library solution "
            "and a separate test file, with concise run instructions. Do not claim "
            "that tests were executed unless they actually were."
        ),
    )
    root = Task(
        objective_id=objective.id,
        title="Deliver the bookstore inventory system",
        description=objective.description,
        acceptance_criteria=(
            "The final deliverable includes a complete Python implementation named inventory.py.",
            "The final deliverable includes automated tests named test_inventory.py.",
            "The implementation supports catalog management, stock receipts, sales, search, and low-stock reporting.",
            "Sales cannot reduce stock below zero, and invalid inputs are handled clearly.",
            "Inventory data can be saved and loaded across application restarts.",
            "The solution uses only the Python standard library.",
            "The final output includes realistic sample usage and clear run instructions.",
            "The implementation and tests are internally consistent and syntactically valid Python.",
        ),
    )

    output_root = Path(os.environ.get("ALICE_AGENT_E2E_OUTPUT_DIR", "gemma_inventory_e2e_output"))
    run_dir = output_root / f"run_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 1_000_000:06d}"
    run_dir.mkdir(parents=True, exist_ok=False)
    database = run_dir / "alice_agent.sqlite3"

    store = SQLiteStore(database)
    store.create_objective(objective, [root])

    workspace = Workspace(run_dir / "workspace")
    tool_executor = ToolExecutor(build_workspace_registry(workspace), journal=store)
    worker = RecordingWorker(ModelWorker(
        logged,
        tool_executor,
        max_tool_calls=20,
        tool_approval=approve_workspace_write,
    ))
    runner = SequentialRunner(
        store=store,
        decomposer=ModelDecomposer(logged),
        worker=worker,
        verifier=ModelVerifier(logged),
        max_depth=3,
        max_tasks=30,
        max_attempts=2,
        max_planning_attempts=2,
    )

    print("\n========== AUTONOMOUS INVENTORY E2E START ==========", flush=True)
    print(f"Model: {model}", flush=True)
    print("Planner prompt is unmodified; no task breakdown is supplied.", flush=True)
    completed = runner.run_ready(objective.id)

    # Re-open SQLite to verify durable task and artifact state.
    reopened = SQLiteStore(database)
    tasks = reopened.get_tasks(objective.id)
    statuses = reopened.get_task_statuses(objective.id)
    by_id = {task.id: task for task in tasks}
    depths = {task.id: task_depth(task, by_id) for task in tasks}
    root_artifacts = reopened.get_artifacts(root.id)
    root_result = reopened.get_result(root.id)
    root_contexts = [context for context in worker.contexts if context.task.id == root.id]

    print("\n========== TASK TREE ==========", flush=True)
    for task in tasks:
        children = [item for item in tasks if item.parent_id == task.id]
        print(
            f"depth={depths[task.id]} status={statuses[task.id].value} "
            f"title={task.title!r} parent={task.parent_id} "
            f"dependencies={task.dependencies} children={len(children)} "
            f"artifacts={[a.name for a in reopened.get_artifacts(task.id)]}",
            flush=True,
        )

    print("\n========== RUN SUMMARY ==========", flush=True)
    print(f"Completed count: {completed}", flush=True)
    print(f"Total tasks: {len(tasks)}", flush=True)
    print(f"Maximum decomposition depth: {max(depths.values(), default=0)}", flush=True)
    print("Model calls: not aggregated by the PydanticAI Agent path.", flush=True)
    print(f"Root status: {statuses[root.id].value}", flush=True)
    print(f"Root result:\n{root_result}", flush=True)
    print(f"Root artifacts: {[(a.name, a.media_type, len(a.content)) for a in root_artifacts]}", flush=True)

    if statuses[root.id] != TaskStatus.COMPLETED:
        raise SystemExit("FAILED: final parent task did not complete and pass verification")
    if max(depths.values(), default=0) < 2:
        raise SystemExit("FAILED: planner did not produce recursive decomposition (depth >= 2)")
    if not root_contexts or not root_contexts[-1].child_results:
        raise SystemExit("FAILED: final parent did not receive completed child results")
    if not root_contexts[-1].child_artifacts:
        raise SystemExit("FAILED: final parent did not receive child artifacts")

    artifacts_by_name = {artifact.name: artifact for artifact in root_artifacts}
    required_files = ("inventory.py", "test_inventory.py")
    for name in required_files:
        artifact = artifacts_by_name.get(name)
        if artifact is None:
            raise SystemExit(f"FAILED: final parent artifact {name!r} is missing")
        if Path(name).name != name:
            raise SystemExit(f"FAILED: unsafe artifact filename {name!r}")
        if not artifact.content.strip():
            raise SystemExit(f"FAILED: final artifact {name!r} is empty")
        try:
            ast.parse(artifact.content, filename=name)
        except SyntaxError as exc:
            raise SystemExit(f"FAILED: {name} has invalid Python syntax: {exc}") from exc
        (run_dir / name).write_text(artifact.content, encoding="utf-8")

    if "unittest" not in artifacts_by_name["test_inventory.py"].content:
        raise SystemExit("FAILED: test_inventory.py does not appear to use unittest")
    if not any(
        context.task.id != root.id and context.conversation == ()
        for context in worker.contexts
    ):
        raise SystemExit("FAILED: no child worker was executed with a fresh empty conversation")

    print("\nPersisted deliverables:")
    for name in required_files:
        print(f"  {run_dir / name}")
    print(f"SQLite database: {database}")
    print(f"Shared workspace: {workspace.root}")
    print("\nWorkspace files:")
    for path in workspace.list_files():
        print(f"  {path}")
    print("\nSyntax checks passed. Generated application code was NOT executed by this harness.")
    print("GEMMA 4 E4B AUTONOMOUS INVENTORY E2E PASSED")


if __name__ == "__main__":
    main()
