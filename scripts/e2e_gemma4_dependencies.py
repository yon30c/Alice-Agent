"""Real Gemma 4 E4B dependency-flow E2E.

Creates two tasks where the second cannot be completed without the first
task's persisted result. No planner or external tools are involved.
Run: python scripts/e2e_gemma4_dependencies.py
"""
import os
import tempfile
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.model_roles import ModelVerifier, ModelWorker
from alice_agent.ollama import OllamaProvider
from alice_agent.runtime import SequentialRunner


class LoggingProvider:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        role = dict(request.metadata).get("role", "model")
        print(
            f"\\n========== GEMMA {role.upper()} START =========="
            f"\\nPrompt characters: {len(request.user_prompt)}",
            flush=True,
        )
        response = self.provider.generate(request)
        print(
            f"========== GEMMA {role.upper()} FINISHED =========="
            f"\\nResponse: {response.content}"
            f"\\nMetadata: {dict(response.metadata)}",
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
            f"\\nWORKER TASK: {context.task.title}"
            f"\\nDEPENDENCY RESULTS: {context.input_results}",
            flush=True,
        )
        return self.worker.execute(context)


def main():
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
    logged_provider = LoggingProvider(provider)

    objective = Objective(
        title="Gemma 4 E4B dependency flow E2E",
        description="Verify that dependency results are persisted and supplied to downstream tasks.",
    )
    source = Task(
        objective_id=objective.id,
        title="Establish the project reference",
        description=(
            "Produce exactly these two facts in a concise result: "
            "project codename ORBIT-27; reference checksum 84. "
            "Do not calculate or transform the checksum."
        ),
        acceptance_criteria=(
            "The result explicitly identifies the project codename as ORBIT-27.",
            "The result explicitly identifies the reference checksum as 84.",
        ),
    )
    dependent = Task(
        objective_id=objective.id,
        title="Transform the dependent reference",
        description=(
            "Use the supplied dependency result as the only source of input. "
            "Identify the project codename and double its reference checksum. "
            "Do not guess or use any value not present in the dependency result."
        ),
        acceptance_criteria=(
            "The result identifies the project codename as ORBIT-27.",
            "The result states that the doubled checksum is 168.",
            "The calculation is based on the supplied dependency result.",
        ),
        dependencies=(source.id,),
    )

    with tempfile.TemporaryDirectory(prefix="alice-agent-gemma-deps-") as directory:
        store = SQLiteStore(Path(directory) / "e2e.sqlite3")
        store.create_objective(objective, [source, dependent])
        worker = RecordingWorker(ModelWorker(logged_provider))
        runner = SequentialRunner(
            store=store,
            worker=worker,
            verifier=ModelVerifier(logged_provider),
            max_attempts=1,
        )
        completed = runner.run_ready(objective.id)
        statuses = store.get_task_statuses(objective.id)
        source_result = store.get_result(source.id)
        dependent_result = store.get_result(dependent.id)

    print("\\n========== DEPENDENCY E2E RESULT ==========")
    print(f"Completed tasks: {completed}")
    print(f"Source status: {statuses[source.id].value}")
    print(f"Dependent status: {statuses[dependent.id].value}")
    print(f"Source result: {source_result}")
    print(f"Dependent result: {dependent_result}")
    print(f"Worker order: {[c.task.title for c in worker.contexts]}")
    print(f"Dependent inputs: {worker.contexts[-1].input_results if worker.contexts else ()}")

    expected_input = ((source.id, source_result),)
    if completed != 2:
        raise SystemExit("FAILED: both tasks were not completed")
    if statuses[source.id] != TaskStatus.COMPLETED:
        raise SystemExit("FAILED: source task was not verified and completed")
    if statuses[dependent.id] != TaskStatus.COMPLETED:
        raise SystemExit("FAILED: dependent task was not verified and completed")
    if len(worker.contexts) != 2 or worker.contexts[0].task.id != source.id:
        raise SystemExit("FAILED: source task did not execute first")
    if worker.contexts[1].task.id != dependent.id:
        raise SystemExit("FAILED: dependent task did not execute second")
    if worker.contexts[1].input_results != expected_input:
        raise SystemExit("FAILED: persisted dependency result was not supplied exactly")
    if not dependent_result or "ORBIT-27" not in dependent_result or "168" not in dependent_result:
        raise SystemExit("FAILED: dependent worker did not produce the expected transformation")

    print("\\nGEMMA 4 E4B DEPENDENCY E2E PASSED")


if __name__ == "__main__":
    main()
