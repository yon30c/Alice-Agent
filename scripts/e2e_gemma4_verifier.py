"""Real Gemma 4 E4B verifier sanity check.

Checks that the model-backed verifier accepts a correct result and rejects
an explicitly incorrect result for the same task.
"""
import os

from alice_agent.core import Task
from alice_agent.model_roles import ModelVerifier
from alice_agent.ollama import OllamaProvider
from alice_agent.runtime import TaskOutput


class LoggingProvider:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        print(
            f"\n========== {dict(request.metadata).get('role', 'MODEL').upper()} START =========="
            f"\nPrompt characters: {len(request.user_prompt)}",
            flush=True,
        )
        response = self.provider.generate(request)
        print(
            f"========== GENERATION FINISHED =========="
            f"\nResponse: {response.content}"
            f"\nMetadata: {dict(response.metadata)}",
            flush=True,
        )
        return response


def main():
    provider = OllamaProvider(
        model=os.environ.get("ALICE_AGENT_MODEL", "gemma4:e4b"),
        base_url=os.environ.get("ALICE_AGENT_OLLAMA_URL", "http://localhost:11434"),
        timeout=300,
        options={
            "temperature": 0,
            "num_ctx": int(os.environ.get("ALICE_AGENT_NUM_CTX", "16384")),
            "num_predict": int(os.environ.get("ALICE_AGENT_NUM_PREDICT", "1024")),
        },
        keep_alive="5m",
    )
    verifier = ModelVerifier(LoggingProvider(provider))
    task = Task(
        objective_id="verifier-e2e",
        title="Calculate 19 + 23",
        description="Calculate the sum of 19 and 23.",
        acceptance_criteria=("The result must state that 19 + 23 = 42.",),
    )

    incorrect = verifier.verify(
        task,
        TaskOutput(result="19 + 23 = 41.", artifacts=()),
    )
    print(f"Incorrect result accepted: {incorrect.accepted}; reason: {incorrect.reason}")
    if incorrect.accepted:
        raise SystemExit("FAILED: verifier accepted an incorrect result")

    correct = verifier.verify(
        task,
        TaskOutput(result="19 + 23 = 42.", artifacts=()),
    )
    print(f"Correct result accepted: {correct.accepted}; reason: {correct.reason}")
    if not correct.accepted:
        raise SystemExit("FAILED: verifier rejected a correct result")

    print("\nGEMMA 4 E4B VERIFIER E2E PASSED")


if __name__ == "__main__":
    main()
