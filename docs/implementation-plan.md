# Implementation Plan

Status: initial implementation decisions.

## 1. Runtime choices

- **Language:** Python. It fits the existing Alice environment and has a mature ecosystem for model and tool integrations, while Alice Agent remains an independently installable project.
- **Persistence for the first standalone milestone:** SQLite. It is built into Python, requires no server, and is sufficient to prove durable objectives, task graphs, attempts, artifacts, and events. Keep storage behind a small interface so a server database can be added later if actual deployment needs it.
- **Model integration:** define a small provider protocol. Start with a deterministic fake provider for lifecycle tests; add Ollama as the first real adapter after the orchestration behavior is proven.
- **Tool integration:** define a small tool protocol and deterministic fake tools for the first proof. Add real tools incrementally with explicit schemas and permissions.
- **Dependencies:** keep the first runtime standard-library-first. Add packages only when a concrete requirement justifies them.

These choices do not make Alice Agent dependent on Alice, PostgreSQL, Ollama, or a particular model.

## 2. Build order

### Stage 1 — Domain and persistence
- Define Objective, Task, Dependency, Attempt, Artifact, and Event records.
- Implement SQLite schema and repository operations.
- Enforce valid state transitions in application code.
- Add graph validation (unknown dependencies, cycles, invalid parent-child relationships, configured limits).

### Stage 2 — Orchestration without a real model
- Implement planner, worker, verifier, and synthesizer interfaces.
- Use a deterministic fake provider to return controlled structured responses.
- Implement context construction and prove that every invocation starts with an empty conversation.
- Implement sequential scheduling, recursive decomposition, bounded retry, pause, and resume.

### Stage 3 — End-to-end proof
- Run the acceptance scenarios in docs/execution-model.md.
- Simulate interruption between task completion and downstream execution.
- Confirm artifacts survive restart and only selected artifacts enter downstream contexts.

### Stage 4 — First real model adapter
- Add Ollama behind the provider interface.
- Keep model names, endpoints, budgets, and timeouts configurable.
- Preserve the same orchestration and context-isolation behavior as the fake provider.

### Stage 5 — Useful capabilities
- Add research tools and source/evidence artifacts.
- Add execution tools with permission checks and side-effect verification.
- Expand tool coverage only when the core lifecycle remains reliable.

## 3. Explicit non-goals for the first code milestone

Do not add a web UI, Telegram integration, Alice integration, multi-agent collaboration, vector memory, PostgreSQL, parallel scheduling, or a plugin marketplace in the first milestone.

The first milestone is a reliable task engine, not a feature-complete assistant.
