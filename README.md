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

## Current implementation

The first runtime foundation is now in place:

- Python package with no runtime dependencies.
- SQLite persistence for objectives, task graphs, artifacts, and lifecycle events.
- Dependency and parent-hierarchy validation, including cycle detection.
- Enforced task-state transitions and recovery of interrupted in-flight tasks.
- Sequential execution of dependency-ready tasks.
- A worker context is constructed from the task and its dependency artifacts only; its conversation starts empty.
- A verifier must accept a result before the task is marked completed.
- A decomposer can recursively split a task into child tasks, with configurable depth and task-count limits.
- A parent is assembled in a new worker context only after all its children are verified; it receives child results and artifacts, not their conversations.
- Child insertion and the parent decomposition state are persisted atomically.

The decomposition interface is model-independent for now. The next milestone is to connect fresh-context planner, worker, and verifier calls to a real model provider. Bounded retries and real tools will follow. No integration with Alice has started.

## Development

Install in editable mode and run the standard-library test suite:

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

See [Architecture](docs/architecture.md) and [Execution Model](docs/execution-model.md) for the design contracts.
