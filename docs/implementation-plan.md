# Implementation Plan

Status: initial runtime and stateless model-role adapters implemented; real model integration pending.

## 1. Runtime choices

- **Language:** Python 3.11+. It fits the existing Alice environment and has a mature ecosystem for model and tool integrations, while Alice Agent remains independently installable.
- **Persistence:** SQLite for the first standalone milestone. It is built into Python, requires no server, and is sufficient to prove durable objectives, task graphs, artifacts, and events.
- **Model integration:** a stateless provider protocol accepts one explicit request and returns one response. A deterministic fake provider supports development and isolation tests; Ollama will be the first real adapter.
- **Tool integration:** define a small tool protocol and deterministic fake tools before adding real tools with explicit schemas and permissions.
- **Dependencies:** keep the runtime standard-library-first. Add packages only when a concrete requirement justifies them.

These choices do not make Alice Agent dependent on Alice, PostgreSQL, Ollama, or a particular model.

## 2. Build order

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
- [ ] Add bounded retries and explicit attempt tracking.
- [ ] Expand interruption/recovery acceptance scenarios.

### Stage 3 — End-to-end proof
- [ ] Run the complete acceptance suite in docs/execution-model.md.
- [ ] Simulate interruption between task completion and downstream execution.
- [ ] Confirm artifacts survive restart and only selected artifacts enter downstream contexts.
- [ ] Exercise the complete planner → worker → verifier lifecycle with the fake provider.

### Stage 4 — First real model adapter
- [ ] Add Ollama behind the provider interface.
- [ ] Keep model names, endpoints, budgets, and timeouts configurable.
- [ ] Preserve the same orchestration and context-isolation behavior as the fake provider.

### Stage 5 — Useful capabilities
- [ ] Add research tools and source/evidence artifacts.
- [ ] Add execution tools with permission checks and side-effect verification.
- [ ] Expand tool coverage only when the core lifecycle remains reliable.

## 3. Explicit non-goals for the first code milestone

Do not add a web UI, Telegram integration, Alice integration, multi-agent collaboration, vector memory, PostgreSQL, parallel scheduling, or a plugin marketplace in the first milestone.

The first milestone is a reliable task engine, not a feature-complete assistant.
