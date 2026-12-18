"""Real Gemma 4 E4B recovery E2E: stop after two tasks, then resume across processes.

Usage:
  python scripts/e2e_gemma4_recovery.py start
  python scripts/e2e_gemma4_recovery.py resume

During resume, press Ctrl+C while a WORKER GENERATION is in progress.
The running attempt remains durable and is recovered as interrupted next time.
"""
import json
import os
from pathlib import Path
import sys

from alice_agent.core import Objective, Task, SQLiteStore
from alice_agent.ollama import OllamaProvider
from alice_agent.model_roles import ModelDecomposer, ModelWorker, ModelVerifier
from alice_agent.runtime import SequentialRunner

DATABASE = Path(os.environ.get(
    "ALICE_AGENT_E2E_DATABASE", "alice-agent-gemma4-e4b-recovery.sqlite3"
))
OBJECTIVE_TITLE = "E2E recovery with real Gemma 4 E4B"
INVALID_RESPONSE = Path("alice-agent-worker-invalid-response.txt")


class LoggingProvider:
    def __init__(self, provider, role):
        self.provider = provider
        self.role = role

    def generate(self, request):
        if self.role == "worker":
            print(
                "\n========== WORKER GENERATION START =========="
                "\nTask metadata: " + str(request.metadata)
                + "\nPrompt characters: " + str(len(request.user_prompt)),
                flush=True,
            )
        response = self.provider.generate(request)
        if self.role == "worker":
            try:
                json.loads(response.content)
            except json.JSONDecodeError as exc:
                INVALID_RESPONSE.write_text(response.content, encoding="utf-8")
                print(
                    "WORKER RETURNED INVALID JSON"
                    f"\nParse error: {exc}"
                    f"\nRaw response saved to: {INVALID_RESPONSE}",
                    flush=True,
                )
            print(
                "========== WORKER GENERATION FINISHED =========="
                f"\nResponse characters: {len(response.content)}"
                f"\nResponse metadata: {dict(response.metadata)}\n",
                flush=True,
            )
        return response


def make_runner(store):
    provider = OllamaProvider(
        model=os.environ.get("ALICE_AGENT_MODEL", "gemma4:e4b"),
        base_url="http://localhost:11434",
        timeout=300,
        options={
            "temperature": 0,
            "num_ctx": int(os.environ.get("ALICE_AGENT_NUM_CTX", "16384")),
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "6144")),
        },
        keep_alive="5m",
    )
    decomposer = ModelDecomposer(LoggingProvider(provider, "planner"))
    worker = ModelWorker(LoggingProvider(provider, "worker"))
    verifier = ModelVerifier(provider)
    return SequentialRunner(
        store=store,
        decomposer=decomposer,
        worker=worker,
        verifier=verifier,
        max_depth=1,
        max_tasks=12,
        max_attempts=2,
        max_planning_attempts=2,
    )


def create_objective(store):
    objective = Objective(
        title=OBJECTIVE_TITLE,
        description=(
            "Desarrollar una guía técnica completa para diseñar un agente "
            "autónomo fiable capaz de resolver objetivos complejos mediante "
            "descomposición recursiva de tareas, ejecución con contextos "
            "independientes, persistencia de resultados, recuperación ante "
            "interrupciones y verificación de entregables. Explicar componentes, "
            "responsabilidades, interacciones y garantías de fiabilidad."
        ),
    )
    root = Task(
        objective_id=objective.id,
        title="Desarrollar la guía técnica del agente autónomo",
        description=objective.description,
        acceptance_criteria=(
            "La guía explica la arquitectura completa.",
            "Se distinguen las responsabilidades de cada componente.",
            "Se explica la persistencia y recuperación.",
            "Se explica la verificación de resultados.",
            "La guía es coherente y técnicamente útil.",
        ),
    )
    store.create_objective(objective, [root])
    print(f"OBJECTIVE_ID={objective.id}", flush=True)
    return objective


def report(store, objective_id):
    tasks = store.get_tasks(objective_id)
    statuses = store.get_task_statuses(objective_id)
    print("\n========== DURABLE STATE ==========")
    for task in tasks:
        attempts = store.get_attempts(task.id)
        print(
            f"{task.title}\n"
            f"  status={statuses[task.id].value}; "
            f"attempts={[a.status for a in attempts]}; "
            f"errors={[a.error_category for a in attempts]}"
        )
    print("\n========== RECOVERY EVENTS ==========")
    for event in store.get_events(objective_id):
        if event["event_type"] in {
            "task_recovered", "attempt_started", "attempt_finished",
            "task_status_changed",
        }:
            print(
                f"{event['event_type']} | task={event['task_id']} | "
                f"{event['payload']}"
            )


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"start", "resume"}:
        raise SystemExit(
            "Usage: python scripts/e2e_gemma4_recovery.py start|resume"
        )

    mode = sys.argv[1]
    if mode == "start":
        if DATABASE.exists():
            raise SystemExit(
                f"{DATABASE} already exists. Remove it only if you want a fresh test."
            )
        store = SQLiteStore(DATABASE)
        objective = create_objective(store)
        runner = make_runner(store)
        print(
            "\nSTART: real Gemma 4 E4B planning + execution. "
            "The first two completed tasks are persisted before this process exits.",
            flush=True,
        )
        completed = runner.run_ready(objective.id, max_tasks=2)
        print(f"Completed in this process: {completed}", flush=True)
        report(store, objective.id)
        print(
            "\nSTART PHASE FINISHED. Run the resume command in a new process.",
            flush=True,
        )
        return

    if not DATABASE.exists():
        raise SystemExit(f"Database not found: {DATABASE}. Run start first.")

    store = SQLiteStore(DATABASE)
    objectives = [
        item for item in store.list_objectives()
        if item["title"] == OBJECTIVE_TITLE
    ]
    if len(objectives) != 1:
        raise SystemExit(
            f"Expected exactly one '{OBJECTIVE_TITLE}' objective; found {len(objectives)}."
        )
    objective_id = objectives[0]["id"]
    print(f"Resuming objective: {objective_id}", flush=True)
    print(
        "If you want to test an interruption during generation, press Ctrl+C "
        "while WORKER GENERATION START is visible.",
        flush=True,
    )
    runner = make_runner(store)
    completed = runner.run_ready(objective_id)
    print(f"Completed in resumed process: {completed}", flush=True)
    report(store, objective_id)
    statuses = store.get_task_statuses(objective_id)
    if all(status.value == "completed" for status in statuses.values()):
        print("\nGEMMA 4 E4B RECOVERY E2E PASSED", flush=True)


if __name__ == "__main__":
    main()
