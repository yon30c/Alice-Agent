import os
import tempfile
from pathlib import Path

from alice_agent.core import Objective, Task, SQLiteStore
from alice_agent.ollama import OllamaProvider
from alice_agent.providers import ModelRequest
from alice_agent.model_roles import (
    ModelDecomposer,
    ModelWorker,
    ModelVerifier,
)
from alice_agent.runtime import SequentialRunner


class PlannerDebugProvider:
    """Registra las solicitudes y respuestas reales del Planner."""

    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        extra = """
ADDITIONAL DECOMPOSITION GUIDANCE:

Split the objective only into genuinely independent pieces of work.

IMPORTANT OUTPUT OWNERSHIP:
- The parent task is the ONLY task responsible for producing the
  final deliverable requested by the user.
- Child tasks must produce intermediate findings, component designs,
  or supporting artifacts only.
- NEVER create a child whose job is to write, assemble, integrate,
  or deliver the final requested document/report/solution.
- After all children finish, the runner executes the parent again.
  The parent receives the children results and artifacts and must
  create the final deliverable itself.

Do not create children just to verify other children, coordinate work,
repeat another task, or produce administrative reports.

Use dependencies only when a child genuinely needs another child's
output before it can execute. Keep independent children dependency-free.

Create no more than six child tasks. Never create a child that produces, structures, assembles, edits, or writes the same final deliverable requested by the parent; that work belongs exclusively to the parent. Prefer fewer useful children over artificial decomposition.
"""

        modified_request = ModelRequest(
            system_prompt=request.system_prompt + "\n\n" + extra,
            user_prompt=request.user_prompt,
            response_format=request.response_format,
            metadata=request.metadata,
        )

        print("\n========== PLANNER REQUEST ==========", flush=True)
        print("SYSTEM PROMPT:\n", modified_request.system_prompt, flush=True)
        print("USER PROMPT:\n", modified_request.user_prompt, flush=True)

        response = self.provider.generate(modified_request)

        print("\n========== PLANNER RAW RESPONSE ==========", flush=True)
        print(response.content, flush=True)
        print("========== END PLANNER RESPONSE ==========\n", flush=True)

        return response


class WorkerDebugProvider:
    """Registra las solicitudes y respuestas reales del Worker."""

    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        print("\n========== WORKER REQUEST ==========", flush=True)
        print("SYSTEM PROMPT:\n", request.system_prompt, flush=True)
        print("USER PROMPT:\n", request.user_prompt, flush=True)
        print("RESPONSE FORMAT:", request.response_format, flush=True)
        print("METADATA:", request.metadata, flush=True)

        response = self.provider.generate(request)

        print("\n========== WORKER RAW RESPONSE ==========", flush=True)
        print(response.content, flush=True)
        print("RESPONSE METADATA:", response.metadata, flush=True)
        print("========== END WORKER RESPONSE ==========\n", flush=True)

        return response


def main():
    print("Preparando prueba E2E de descomposición...")

    with tempfile.TemporaryDirectory() as temp_dir:
        database = Path(temp_dir) / "end_to_end.sqlite3"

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

        store = SQLiteStore(database)

        objective = Objective(
            title="Diseñar una arquitectura de agente autónomo fiable",
            description=(
                "Desarrollar una guía técnica completa para diseñar un agente "
                "autónomo capaz de resolver objetivos complejos mediante "
                "descomposición recursiva de tareas, ejecución con contextos "
                "independientes, persistencia de resultados, recuperación ante "
                "interrupciones y verificación de entregables. La guía debe "
                "explicar los componentes, sus responsabilidades, las "
                "interacciones entre ellos y cómo garantizar la fiabilidad "
                "del sistema."
            ),
        )

        root_task = Task(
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

        store.create_objective(objective, [root_task])

        decomposer = ModelDecomposer(PlannerDebugProvider(provider))
        worker = ModelWorker(WorkerDebugProvider(provider))
        verifier = ModelVerifier(provider)

        runner = SequentialRunner(
            store=store,
            decomposer=decomposer,
            worker=worker,
            verifier=verifier,
            max_depth=1,
            max_tasks=8,
            max_attempts=2,
            max_planning_attempts=2,
        )

        print("Ejecutando objetivo...\n")
        completed = runner.run_ready(objective.id)

        tasks = store.get_tasks(objective.id)
        statuses = store.get_task_statuses(objective.id)

        print("\n========== RESULTADO GENERAL ==========")
        print("Tareas completadas por el Runner:", completed)
        print("Total de tareas creadas:", len(tasks))

        print("\n========== ESTADO DE LAS TAREAS ==========")

        for task in tasks:
            status = statuses[task.id]
            result = store.get_result(task.id)
            artifacts = store.get_artifacts(task.id)
            attempts = store.get_attempts(task.id)

            print(f"\nTítulo: {task.title}")
            print(f"ID: {task.id}")
            print(f"Estado: {status.value}")
            print(f"Padre: {task.parent_id}")
            print(f"Dependencias: {task.dependencies}")
            print(f"Resultado disponible: {bool(result)}")
            print(f"Artefactos: {len(artifacts)}")
            print(f"Intentos: {len(attempts)}")

            for attempt in attempts:
                print(
                    f"  Intento {attempt.number}: "
                    f"estado={attempt.status}, "
                    f"error={attempt.error_category}, "
                    f"detalle={attempt.error_message}"
                )

            for artifact in artifacts:
                print(
                    f"  Artefacto: {artifact.name} "
                    f"({len(artifact.content)} caracteres)"
                )

        print("\n========== EVENTOS ==========")

        for event in store.get_events(objective.id):
            print(
                f"{event['event_type']} | "
                f"task={event['task_id']} | "
                f"{event['payload']}"
            )

        print("\n========== RESULTADO FINAL DEL PADRE ==========")

        final_result = store.get_result(root_task.id)
        print(final_result or "El padre todavía no tiene resultado.")

        print("\n========== RESUMEN DE ESTADOS ==========")

        counts = {}
        for status in statuses.values():
            counts[status.value] = counts.get(status.value, 0) + 1

        for status, count in counts.items():
            print(f"{status}: {count}")

        print("\n========== FIN DE LA PRUEBA ==========")


if __name__ == "__main__":
    main()
