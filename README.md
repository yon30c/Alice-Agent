# Alice Agent

Alice Agent is an independent agent runtime being designed from scratch. It will be developed and tested separately before any integration with Alice.

Its primary purpose is to complete large objectives by decomposing them into small, independently executable subtasks. Every subtask starts with a fresh model context and receives only the objective, instructions, and persisted outputs it needs.

## Core principle

**Model context is disposable; work state is persistent.**

The system, not the model's conversation history, owns the objective, task graph, execution status, artifacts, dependencies, and recovery information.

## Core capabilities

- **Deep Research:** investigate questions, gather and compare evidence, analyze documents, and produce source-backed findings.
- **Autonomous Execution:** plan and perform tool-mediated actions, inspect their results, recover from bounded failures, and verify completion.

Both capabilities use the same task orchestration and execution engine.

## Architectural invariants

1. A large objective can be decomposed recursively into smaller subtasks.
2. Every subtask runs in a fresh, isolated model context.
3. A subtask receives only the context explicitly assembled for it.
4. Results and state are persisted outside model context before execution context is discarded.
5. Dependencies determine which results a subtask may consume.
6. Completion requires verification against the subtask's acceptance criteria.
7. Interrupted work resumes from persisted state, not from a reconstructed conversation.
8. The orchestration layer enforces limits and state transitions; model output alone cannot mark work complete.

## Project status

The project is in its architecture-definition phase. No runtime implementation or integration with Alice has started.

See [Architecture](docs/architecture.md) for the initial design.
