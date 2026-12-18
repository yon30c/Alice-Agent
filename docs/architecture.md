# Initial Architecture

Status: proposed foundation, subject to refinement before implementation.

## 1. Design goal

Alice Agent must handle objectives that exceed the useful context or execution budget of a single model call. It does this by turning an objective into a persisted task graph and executing each task in a new model context.

The model is a worker and decision-maker for a bounded step. It is not the source of truth for the overall job.

## 2. Main flow

```text
User objective
     |
     v
Objective record
     |
     v
Planner invocation (fresh context)
     |
     v
Persisted task graph
     |
     v
Scheduler selects ready task
     |
     v
Build minimal task context
     |
     v
Worker invocation (fresh context)
     |
     v
Tool actions / research / analysis
     |
     v
Persist task result and execution events
     |
     v
Verification invocation (fresh context, when needed)
     |
     +---- accepted ----> mark task complete
     |
     +---- too large ---> recursively decompose
     |
     +---- failed ------> bounded recovery or pause
     |
     v
Scheduler continues until objective is complete
     |
     v
Final synthesis invocation (fresh context)
```

## 3. Components

### Objective and Task Store

The durable source of truth. It stores:
- the original objective and constraints;
- task identifiers, parent-child relationships, and dependencies;
- task instructions and acceptance criteria;
- status, attempts, and timestamps;
- references to input and output artifacts;
- execution events and verification outcomes.

The store must not depend on retaining model prompts or hidden reasoning.

### Planner

Receives an objective and creates a task graph. It may also split an existing task when that task is too broad, ambiguous, or likely to exceed its execution budget.

The planner must define for each task:
- a bounded objective;
- explicit deliverables;
- acceptance criteria;
- dependencies;
- the information it needs from earlier work;
- a reasonable execution budget.

Planning is iterative: a task can be decomposed again during execution. The planner must not assume that the first plan is perfect.

### Scheduler / Orchestrator

A deterministic application component that:
- selects tasks whose dependencies are satisfied;
- enforces concurrency, retry, and resource limits;
- creates and tracks execution attempts;
- persists state transitions;
- handles pause, cancellation, and resume;
- dispatches planning, worker, and verification invocations.

The model may recommend actions, but the orchestrator validates and applies state transitions.

### Context Builder

Builds a clean, task-specific input for every model invocation. It includes only:
- the task objective and instructions;
- relevant global constraints;
- acceptance criteria;
- explicitly selected upstream artifacts;
- available tool descriptions and permissions.

It does not include prior worker conversations, unrelated task outputs, or the full project transcript by default.

A new model invocation means a new context. No worker is expected to remember a previous invocation.

### Worker

Executes one bounded task. Depending on task type, it may research, analyze, write, or use tools.

A worker returns a structured result and does not directly mutate the overall task graph or declare the parent objective complete.

### Verifier

Checks the produced artifact against the task's acceptance criteria. Verification can be programmatic, model-assisted, or both.

A task is not complete merely because the worker says it is complete. Failed verification can request a correction, a decomposition, or human intervention.

### Artifact Store

Stores durable outputs separately from prompts and execution contexts. Artifacts can include research notes, source references, files, structured data, and task reports.

Downstream tasks receive references to selected artifacts, not entire upstream conversations.

## 4. Task graph

Use a dependency graph rather than a fixed linear checklist.

A task can have:
- a parent task, if it was created by decomposition;
- zero or more dependencies;
- zero or more child tasks;
- one or more execution attempts;
- input and output artifact references.

A task is ready only when all required dependencies have completed and their required outputs are available.

The graph should support independent tasks running concurrently in the future. The initial implementation can execute ready tasks sequentially; concurrency must not be required to prove the architecture.

## 5. Fresh-context contract

Every planner, worker, and verifier invocation starts with an empty model conversation.

The Context Builder assembles a bounded input from persisted records and selected artifacts. Context is never passed implicitly from one invocation to another.

After an invocation:
1. validate its structured response;
2. persist events and produced artifacts;
3. update task state through the orchestrator;
4. discard the invocation context.

If an invocation fails before any side-effecting tool is called, the attempt can be retried under bounded policy. Once a side-effecting tool has been invoked, an unsuccessful or interrupted attempt is blocked until its journal entries are reconciled.

## 6. Result contract

Each worker should return a structured result containing at least:
- task identifier and attempt identifier;
- outcome: completed, needs_decomposition, blocked, or failed;
- concise summary of work performed;
- artifact references;
- evidence or source references where applicable;
- unresolved questions, assumptions, and limitations;
- suggested next action, if the task cannot be completed.

The orchestrator validates this result. A worker's claim of success is not sufficient for completion.

## 7. Recovery and limits

The runtime must persist progress at task and action boundaries. Recovery should resume from the last confirmed state, not replay an entire project from memory.

Retries must be bounded. Repeated identical failures should trigger backoff or a paused state rather than an infinite loop.

The orchestrator should enforce limits such as:
- maximum decomposition depth;
- maximum task count;
- maximum attempts per task;
- execution time and token budgets;
- tool permissions and approval requirements.

Limits are configuration, not hard-coded assumptions in model prompts.

## 8. Deep Research and Autonomous Execution

These are task capabilities, not separate agent architectures.

- Deep Research tasks gather evidence, compare sources, track uncertainty, and produce cited findings.
- Autonomous Execution tasks perform tool-mediated actions, inspect outcomes, and verify side effects.

Both use the same planner, task graph, context builder, scheduler, persistence, and verification lifecycle.

## 9. Model and tool boundaries

The runtime should not be tied to one model vendor. Model invocation and tool execution sit behind small interfaces so local Ollama models and other compatible providers can be supported.

Tool execution is separate from model reasoning. Tools have explicit schemas, permissions, validation, and structured results. Risky or irreversible actions require policy checks and, where appropriate, user approval.

## 10. Tool boundary

Tools are registered application capabilities, not arbitrary model-generated code. Each registration supplies a stable name, description, input schema, trusted handler, and permission level. The executor accepts only registered names, validates arguments before calling a handler, and returns a structured success/error result. Write/destructive tools require an action journal by default; only explicitly marked local test tools may opt out. The initial schema validator intentionally supports a small JSON Schema subset (object properties, required fields, primitive/container types, enums, and additional-properties control).

Read-only tools may execute directly. Write and destructive tools require an explicit approval flag from the calling application; model output cannot grant its own approval. The executor never retries a tool call, because repeating a side effect may be unsafe. Tool handlers must return JSON-serializable output. The first fake tools exercise this boundary without external access or real side effects. When configured with the SQLite action journal, the executor persists each approved write/destructive invocation before calling its handler and records the final outcome; read-only calls are not journaled. An invocation still marked running at restart becomes unknown, never automatically replayed. If a task attempt fails or is interrupted after any tool invocation, the task is blocked for reconciliation instead of being retried. The journal records arguments and outputs for reconciliation; tool adapters must not accept credentials or secrets as arguments. An unknown invocation can be reconciled only while its task is blocked, with an explicit succeeded/failed outcome and a non-empty verification note. A blocked task can return to pending only after all invocations have known outcomes. When a resumed task requests the same write again with identical canonical arguments, the executor returns the confirmed prior output instead of invoking the handler again.

## 11. Deliberately out of scope for the first implementation

- multi-agent swarms or agent-to-agent negotiation;
- autonomous self-modification or self-training;
- a complex memory system;
- mandatory parallel execution;
- integration with Alice before standalone behavior is proven;
- adoption of a heavyweight agent framework without a demonstrated need.

## 12. First implementation milestone

Prove the core lifecycle with a small standalone runtime:

1. accept an objective;
2. create and persist a task graph;
3. execute a task in a fresh model context;
4. persist its result as an artifact;
5. discard that context;
6. pass only selected artifacts to a dependent task in another fresh context;
7. verify completion;
8. resume correctly after a simulated interruption.

This milestone tests the defining property of Alice Agent before adding broad tool integrations.
