# Alice Agent

Alice Agent is an independent agent runtime. It will be developed and tested separately before any integration with Alice, reusing proven open-source components whenever they are a good fit.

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

The first runtime foundation is in place:

- Python package with PydanticAI as the model interaction layer.
- SQLite persistence for objectives, task graphs, artifacts, and lifecycle events.
- Dependency and parent-hierarchy validation, including cycle detection.
- Enforced task-state transitions and recovery of interrupted in-flight tasks.
- Sequential execution of dependency-ready tasks.
- Fresh worker contexts assembled only from explicitly selected dependency and child outputs.
- Recursive decomposition with configurable depth and task-count limits.
- Parent assembly only after all child tasks are verified.
- A stateless model-provider contract: each generation receives one explicit request and no implicit conversation history.
- A deterministic fake provider that records requests for isolation tests.
- Durable execution-attempt records, including attempt number, status, output, failure category, concise error, and timestamps.
- Bounded worker/verifier retries with a fresh context per attempt and only concise prior failure notes carried forward.
- Interrupted in-flight attempts are marked interrupted during recovery; tasks without tool activity return to pending, while tasks with tool activity are blocked for reconciliation.
- Separate model-backed adapters for decomposition, task execution, and verification. Each role makes its own provider call and validates its structured response.
- An explicit tool registry/executor with argument validation, structured results, and approval gates for write/destructive capabilities.
- Deterministic fake tools (`echo`, `add`, and an in-memory write tool) for exercising tool safety without external side effects.
- PydanticAI manages bounded native tool-calling loops inside a worker invocation; the surrounding runtime discards that model context when the task attempt ends.
- Application-controlled approval callback for write/destructive tools; model requests cannot approve themselves.
- SQLite durable action journal records approved write/destructive calls before execution and records their outcomes.
- Interrupted in-flight tool calls become `unknown`; tasks with tool activity are blocked for reconciliation rather than retried.
- Write/destructive tool definitions require a durable journal by default; local fake tools can explicitly opt out.
- Blocked tasks require explicit reconciliation of every invocation before resuming; previously confirmed identical writes are not executed again.
- Bounded planner retries with durable lifecycle events; model-backed planning receives concise feedback from prior failed attempts.
- Optional exponential retry backoff, disabled by default and capped at 30 seconds per delay.

The model roles use PydanticAI Agents over Ollama's native `/api/chat` endpoint through PydanticAI's `FunctionModel` adapter. Each planner, worker, and verifier invocation creates a fresh Agent; native timeout, context length, generation options, output-token budget, thinking, and keep-alive settings remain available. Worker tools are built from the existing registry schemas and delegate execution to the guarded ToolExecutor, preserving approval and durable-journal rules. The older stateless provider path remains available for deterministic unit-test fakes.

## Development

Install in editable mode and run the test suite:

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

See [Architecture](docs/architecture.md) and [Execution Model](docs/execution-model.md) for the design contracts. See [Open-source Reuse](docs/open-source-reuse.md) for reviewed upstream components, licensing notes, and integration priorities.

## Operator CLI

Install the package in editable mode, then inspect persisted work with:

```bash
alice-agent --db ./alice-agent.db list
alice-agent --db ./alice-agent.db show <objective-id>
alice-agent --db ./alice-agent.db task <task-id>
```

The database path can also be supplied through `ALICE_AGENT_DB`. The CLI can reconcile an unknown side-effecting tool invocation only after its real-world outcome has been checked, then resume the blocked task:

```bash
alice-agent --db ./alice-agent.db reconcile <invocation-id> --outcome succeeded --note "Verified in the target system" --output '{"id":"remote-123"}'
alice-agent --db ./alice-agent.db resume <task-id>
```

For a confirmed failed action, use `--outcome failed` without `--output`. Reconciliation records the operator's verified outcome; it does not inspect or change the external system itself. The CLI never retries a tool action automatically.
