"""Real Gemma 4 E4B artifact persistence and handoff E2E.

The first task must create a structured artifact. The runner persists it in
SQLite and supplies it to a dependent task in a fresh worker context. Python
checks the persisted bytes and the exact downstream input independently of
the model verifier.

Run: python scripts/e2e_gemma4_artifacts.py
"""

import os
import re
import tempfile
from pathlib import Path

from alice_agent.core import Objective, SQLiteStore, Task, TaskStatus
from alice_agent.model_roles import ModelVerifier, ModelWorker
from alice_agent.ollama import OllamaProvider
from alice_agent.runtime import SequentialRunner


ARTIFACT_NAME = "project_reference.md"
ARTIFACT_MEDIA_TYPE = "text/markdown"


class LoggingProvider:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        role = dict(request.metadata).get("role", "model")
        print(
            f"\n========== GEMMA {role.upper()} START =========="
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
            f"\nINPUT ARTIFACTS: "
            f"{[(item.name, item.media_type, len(item.content)) for item in context.input_artifacts]}",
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
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "3072")),
        },
        keep_alive="5m",
    )
    logged_provider = LoggingProvider(provider)

    objective = Objective(
        title="Gemma 4 E4B artifact persistence E2E",
        description=(
            "Verify that a model-created artifact is persisted in SQLite, "
            "then passed intact to a dependent worker invocation."
        ),
    )
    source = Task(
        objective_id=objective.id,
        title="Create the project reference artifact",
        description=(
            "Create one complete Markdown artifact named "
            f"{ARTIFACT_NAME!r} with media type {ARTIFACT_MEDIA_TYPE!r}. "
            "It must contain these exact facts as clearly labeled fields: "
            "Project codename: ORBIT-27; Region: Santiago; "
            "Reference checksum: 84; Multiplier: 3. "
            "The result field should briefly say that the reference artifact "
            "was created. Do not calculate the final transformed checksum."
        ),
        acceptance_criteria=(
            f"An artifact named exactly {ARTIFACT_NAME} is included.",
            f"The artifact media_type is exactly {ARTIFACT_MEDIA_TYPE}.",
            "The artifact content explicitly contains Project codename: ORBIT-27.",
            "The artifact content explicitly contains Region: Santiago.",
            "The artifact content explicitly contains Reference checksum: 84.",
            "The artifact content explicitly contains Multiplier: 3.",
        ),
    )
    dependent = Task(
        objective_id=objective.id,
        title="Consume the persisted reference artifact",
        description=(
            "Read the supplied dependency artifact named "
            f"{ARTIFACT_NAME}. Use that artifact as the only source of facts. "
            "Report its project codename and region, then calculate "
            "Reference checksum multiplied by Multiplier. Show the calculation "
            "and the resulting value. Do not infer or invent missing values."
        ),
        acceptance_criteria=(
            "The result identifies the project codename as ORBIT-27.",
            "The result identifies the region as Santiago.",
            "The result shows the calculation 84 multiplied by 3.",
            "The result states that the transformed checksum is 252.",
        ),
        dependencies=(source.id,),
    )

    with tempfile.TemporaryDirectory(prefix="alice-agent-gemma-artifacts-") as directory:
        database = Path(directory) / "e2e.sqlite3"
        store = SQLiteStore(database)
        store.create_objective(objective, [source, dependent])

        worker = RecordingWorker(ModelWorker(logged_provider))
        runner = SequentialRunner(
            store=store,
            worker=worker,
            verifier=ModelVerifier(logged_provider),
            max_attempts=1,
        )
        completed = runner.run_ready(objective.id)

        # Re-open the database to prove that artifact data survives store
        # recreation, rather than merely remaining in an in-memory object.
        reopened_store = SQLiteStore(database)
        statuses = reopened_store.get_task_statuses(objective.id)
        source_result = reopened_store.get_result(source.id)
        dependent_result = reopened_store.get_result(dependent.id)
        persisted_artifacts = reopened_store.get_artifacts(source.id)

    source_artifact = next(
        (item for item in persisted_artifacts if item.name == ARTIFACT_NAME),
        None,
    )
    dependent_context = next(
        (context for context in worker.contexts if context.task.id == dependent.id),
        None,
    )

    print("\n========== ARTIFACT E2E RESULT ==========")
    print(f"Completed tasks: {completed}")
    print(f"Source status: {statuses[source.id].value}")
    print(f"Dependent status: {statuses[dependent.id].value}")
    print(f"Source result: {source_result}")
    print(f"Persisted artifacts: {[(a.name, a.media_type, len(a.content)) for a in persisted_artifacts]}")
    print(f"Persisted artifact content:\n{source_artifact.content if source_artifact else None}")
    print(f"Dependent result: {dependent_result}")
    print(
        "Dependent input artifacts: "
        f"{[(a.name, a.media_type, len(a.content)) for a in dependent_context.input_artifacts] if dependent_context else None}"
    )

    if completed != 2:
        raise SystemExit("FAILED: both tasks were not completed")
    if statuses[source.id] != TaskStatus.COMPLETED:
        raise SystemExit("FAILED: artifact-producing task was not verified")
    if statuses[dependent.id] != TaskStatus.COMPLETED:
        raise SystemExit("FAILED: dependent task was not verified")
    if len(worker.contexts) != 2 or worker.contexts[0].task.id != source.id:
        raise SystemExit("FAILED: artifact producer did not execute first")
    if dependent_context is None:
        raise SystemExit("FAILED: dependent worker did not execute")
    if source_artifact is None:
        raise SystemExit("FAILED: artifact was not persisted in SQLite")
    if source_artifact.media_type != ARTIFACT_MEDIA_TYPE:
        raise SystemExit("FAILED: persisted artifact media type changed")
    required_facts = (
        "Project codename: ORBIT-27",
        "Region: Santiago",
        "Reference checksum: 84",
        "Multiplier: 3",
    )
    # Markdown may bold field labels (for example, **Label:** value).
    # Ignore presentation markup while still checking every exact fact.
    normalized_content = re.sub(r"[*_`]", "", source_artifact.content)
    if any(fact not in normalized_content for fact in required_facts):
        raise SystemExit("FAILED: persisted artifact is missing required content")
    if dependent_context.input_artifacts != (source_artifact,):
        raise SystemExit("FAILED: dependent worker did not receive the exact persisted artifact")
    if not dependent_result:
        raise SystemExit("FAILED: dependent task produced no result")
    if any(value not in dependent_result for value in ("ORBIT-27", "Santiago", "84", "3", "252")):
        raise SystemExit("FAILED: dependent result did not transform the artifact data")

    print("\nGEMMA 4 E4B ARTIFACT E2E PASSED")


if __name__ == "__main__":
    main()
