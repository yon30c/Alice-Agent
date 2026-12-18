# Implementation Plan

Status: initial runtime, stateless model roles, and Ollama adapter implemented; live-model acceptance run pending.

## 1. Runtime choices

- **Language:** Python 3.11+. Alice Agent remains independently installable.
- **Persistence:** SQLite for the first standalone milestone.
- **Model integration:** stateless provider protocol. Each generation sends one explicit request. The fake provider supports deterministic tests; the Ollama adapter uses the standard-library HTTP client and the `/api/generate` endpoint.
- **Tool integration:** define a small tool protocol and deterministic fake tools before adding real tools with explicit schemas and permissions.
- **Dependencies:** standard-library-first; no runtime dependencies are currently required.

## 2. Build order

The runtime foundation is implemented, but the first end-to-end acceptance milestone is **not yet proven**. Do not treat unit coverage or the presence of individual components as evidence that the complete lifecycle works across process restarts.

### Stage 1 — Domain and persistence
- [x] Define Objective, Task, and Artifact records.
- [x] Implement SQLite persistence for objectives, task graphs, artifacts, and events.
- [x] Enforce valid task-state transitions.
- [x] Validate dependencies, parent relationships, and graph cycles.

### Stage 2 — Orchestration and model contracts
- [x] Implement sequential scheduling and fresh worker-context construction.
- [x] Implement recursive decomposition and parent assembly.
- [x] Add configurable decomposition depth and task-count limits.
- [x] Define a stateless model-provider protocol and deterministic fake provider.
- [x] Add independent model-backed decomposer, worker, and verifier adapters.
- [x] Add tests for provider isolation and structured role responses.
- [x] Add durable attempt records and bounded worker/verifier retries.
- [x] Give each retry a fresh context with concise prior failure notes.
- [x] Mark unfinished attempts as interrupted during recovery.
- [x] Test transient worker failure, verification rejection, retry exhaustion, and interrupted-attempt recovery.
- [x] Add bounded retry policy for planner/decomposer calls and optional capped backoff.
- [ ] Expand crash-boundary recovery acceptance scenarios.

### Stage 3 — Ollama adapter
- [x] Implement Ollama `/api/generate` adapter with no chat history.
- [x] Configure model, base URL, timeout, generation options, and keep-alive.
- [x] Support JSON response mode for structured model roles.
- [x] Add mocked HTTP tests for request shape and response validation.
- [ ] Run a live smoke test against the intended local Ollama instance.
- [ ] Exercise planner → worker → verifier with the real model.

### Stage 4 — End-to-end proof
- [x] Add a deterministic end-to-end test covering recursive planning, independently verified child executions, durable artifacts, restart after a completed child, parent synthesis, and final verification (`tests/test_end_to_end.py`).
- [ ] Run the complete acceptance suite in docs/execution-model.md; the new test has been authored but not executed in this environment.
- [x] Simulate a restart between a verified child completion and the next child dispatch; confirm persisted child results/artifacts are reused.
- [ ] Add crash-boundary tests for interruption during verification and while a side-effecting action is running.
- [ ] Confirm selected dependency artifacts are isolated from unrelated task outputs across a restarted run.
- [ ] Exercise the complete lifecycle with both fake and real providers.

### Stage 5 — Useful capabilities
- [ ] Add research tools and source/evidence artifacts.
- [ ] Add execution tools with permission checks and side-effect verification.
- [ ] Expand tool coverage only when the core lifecycle remains reliable.

## 3. Explicit non-goals for the first code milestone

Do not add a web UI, Telegram integration, Alice integration, multi-agent collaboration, vector memory, PostgreSQL, parallel scheduling, or a plugin marketplace.

The first milestone is a reliable task engine, not a feature-complete assistant.
