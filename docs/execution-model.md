# Execution Model

Status: design contract; initial persistence and recursive sequential execution are implemented.

This document makes the task lifecycle explicit. It is intentionally narrower than a full agent framework.

## 1. Unit of isolation

A **task execution** is one bounded worker run with a newly created model conversation.

The worker may perform a short tool-use loop inside that run when needed. It must not inherit messages from another task execution. When the run ends, its model context is discarded. If the task cannot safely finish within its configured budget, it returns `needs_decomposition` or `blocked`; the orchestrator creates a new planning invocation and smaller child tasks.

A retry is also a new execution with a fresh context. It receives the task definition, relevant persisted artifacts, and a concise failure record—not the previous attempt's conversation.

Planner, worker, and verifier calls are separate fresh-context invocations too.

## 2. Durable records

The first implementation needs only these logical records:

### Objective
- `id`
- `goal`
- `constraints`
- `status`
- `created_at`, `updated_at`

### Task
- `id`, `objective_id`, optional `parent_task_id`
- `title`, `instruction`, `acceptance_criteria`
- `status`
- `dependencies` (task IDs)
- `input_artifact_ids`, `output_artifact_ids`
- `depth`, `attempt_count`
- `created_at`, `updated_at`

### Execution attempt
- `id`, `task_id`
- `role` (planner, worker, verifier, synthesizer)
- `status`
- `started_at`, `finished_at`
- `budget` and measured usage when available
- `error_category` and a safe, concise error description

Do not persist hidden chain-of-thought. Persist decisions that affect execution, tool/action records, results, and evidence.

### Artifact
- `id`, `objective_id`, optional `task_id`
- `kind`, `content` or storage reference
- `metadata`, `created_at`
- optional source/evidence references

### Event
Append-only record of meaningful state changes and actions:
- `id`, `objective_id`, optional `task_id`, optional `attempt_id`
- `event_type`, `payload`, `created_at`

Events explain what the runtime did. Current task/objective records provide the efficient current state. Events are not a substitute for artifacts.

## 3. State machines

### Objective states
- `pending`
- `running`
- `paused`
- `completed`
- `failed`
- `cancelled`

### Task states
- `pending`: created but not ready or not yet scheduled.
- `ready`: dependencies are satisfied.
- `running`: an attempt is active.
- `needs_decomposition`: task is too broad or exceeds its safe budget.
- `blocked`: cannot proceed without missing input, permission, or user decision.
- `verifying`: worker output is awaiting acceptance checks.
- `completed`: acceptance criteria passed and outputs are persisted.
- `failed`: bounded recovery was exhausted or the task is unrecoverable.
- `cancelled`: explicitly cancelled.

Only the orchestrator performs state transitions. Model responses are proposals that must be validated.

## 4. Lifecycle

1. Persist the objective before calling a model.
2. Invoke the planner with a fresh context and the objective's goal/constraints.
3. Validate and persist the proposed task graph. Reject malformed graphs, unknown dependencies, cycles, and limit violations.
4. Mark tasks ready only when all dependencies are completed and required artifacts exist.
5. Select one ready task (sequential execution in the first milestone).
6. Build a fresh worker context from the task definition, global constraints, tool permissions, and explicitly selected artifacts.
7. Execute within task-specific time/token/tool budgets.
8. Validate the worker result and persist its artifacts and events before changing task state.
9. If complete, send the output through verification. If too large, decompose it. If blocked, pause or request intervention. If failed, apply bounded recovery.
10. Continue until all required leaf tasks are completed.
11. Invoke final synthesis with a fresh context and only the objective plus selected completed artifacts.
12. Verify and persist the final deliverable, then mark the objective completed.

## 5. Dependency and artifact passing

A task must explicitly declare which upstream artifacts it needs. The Context Builder must not automatically include all outputs from the objective.

Artifact references should include enough metadata to select and validate the right version. Large artifacts should be read selectively or passed by reference with a task-specific excerpt, not copied wholesale into every prompt.

A task may run only when its declared dependencies are complete. Independent ready tasks may later run concurrently, but the initial runtime remains sequential to keep recovery and correctness simple.

## 6. Recursive decomposition rules

A task may be decomposed when:
- its scope cannot fit within the configured execution budget;
- it contains separable deliverables;
- it requires multiple independent research or action tracks;
- the worker cannot make safe progress without splitting the work.

Every child task must have a bounded deliverable and acceptance criteria. The parent is not completed by the planner merely creating children. It becomes eligible for completion only after all required children are completed, their outputs are available, and the parent-level result is assembled and verified.

Reject decomposition that creates empty tasks, duplicate work without justification, dependency cycles, or depth/task-count limit violations.

## 7. Current runtime coverage

The Python runtime implements SQLite-backed objectives and tasks, graph validation, task lifecycle transitions, event records, result/artifact persistence, and a sequential runner. The runner supports an injected decomposer, recursively inserts child tasks within configured depth/task-count limits, and assembles a parent only after all children are verified. Parent insertion and its `needs_decomposition` state are committed atomically.

Each worker invocation receives a newly constructed context with an empty conversation field. Dependency results/artifacts and completed child outputs are passed explicitly. The stateless provider contract has a fake provider and an Ollama `/api/generate` adapter. Model-backed decomposer, worker, and verifier roles issue independent calls.

Worker/verifier execution attempts are persisted with monotonically increasing per-task numbers, status, output, concise error category/message, and timestamps. The runner bounds attempts with `max_attempts` (default 2). Every retry starts a new worker context and receives only concise failure records from earlier attempts. Verification rejection is treated as a failed attempt. On restart, unfinished attempts are marked `interrupted`. Tasks without tool activity return to `pending`; tasks with any tool activity become `blocked` for reconciliation, preventing accidental side-effect replay. Planner/decomposer calls also use a bounded retry budget (`max_planning_attempts`, defaulting to `max_attempts`); failures and successful planning calls are persisted as task events. Model-backed planning receives concise failure feedback on retries. Optional exponential backoff is configurable and defaults to zero seconds.

## 8. Tool execution boundary

A worker may optionally run a bounded tool-use loop inside its task execution. Each model request remains stateless; the current task's tool results are supplied explicitly on the next request and discarded when the worker returns. The loop can invoke only registered tools, validates each argument object against its declared schema, and returns structured tool errors to the model so it can adjust. The default maximum is five tool calls per task execution.

Read-only tools are callable directly. Write/destructive tools are denied unless an application-provided approval callback approves that specific tool and argument set. The model cannot approve its own request. Tool calls are not automatically retried. The SQLite action journal persists approved write/destructive calls before handler execution, then records succeeded/failed outcomes; read-only calls are not journaled. If a process stops while an invocation is running, recovery marks it unknown because the external effect may already have happened. Unknown actions are never retried automatically and require reconciliation before any deliberate retry. More generally, if an attempt fails after any tool invocation, or is interrupted after tool activity, its task becomes blocked so a later worker attempt cannot silently repeat the action. Write/destructive tool definitions require a journal unless explicitly marked as local-only test tools. Journaled arguments and outputs can contain sensitive data, so tool adapters must not accept credentials/secrets as arguments and deployments must protect the database.

## 9. Recovery semantics

- A process restart must not erase objective, task, artifact, or event records.
- A task left in `running` without a live attempt is reconciled as interrupted.
- Recovery starts a new attempt with a fresh context only when the interrupted attempt had no tool activity; otherwise the task is blocked for reconciliation.
- A previous attempt's persisted artifacts may be reused only if they were fully written and validated.
- Retries are bounded and use backoff for repeated transient failures.
- Repeating the same failed action without changing inputs or strategy is not considered recovery.
- Tool invocations interrupted while running are marked `unknown`; they are never replayed automatically.
- Unknown side effects must be reconciled before any deliberate retry of a non-idempotent action. Reconciliation records an operator-supplied verified outcome and note. A blocked task can return to pending only after every journaled invocation has a known outcome. On a resumed task, an identical previously confirmed write (same task, tool name, and canonical arguments) returns its recorded output instead of invoking the handler again.

## 10. First milestone acceptance criteria

The first end-to-end proof is successful only when a standalone test can demonstrate:

1. A parent objective is split into at least two dependent/independent tasks.
2. Each worker invocation starts with no prior conversation messages.
3. A downstream worker receives a selected upstream artifact but not the upstream worker transcript.
4. Each task result is persisted before its execution context is discarded.
5. The orchestrator rejects a worker's unsupported claim of completion when acceptance criteria fail.
6. An oversized task can be split into child tasks and later assembled.
7. An interrupted task can resume in a fresh attempt using persisted state.
8. The final objective is completed only after the final deliverable is verified.

The proof should use a deterministic fake model and fake tools first. A real local model adapter comes after the orchestration lifecycle is proven.
