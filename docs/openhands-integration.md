# OpenHands-inspired execution integration

## Decision

Alice-Agent keeps ownership of objective planning, task dependencies, fresh model
contexts, SQLite state, retries, verification, and side-effect reconciliation.
Those responsibilities already exist in `SequentialRunner`, `SQLiteStore`,
`ToolExecutor`, and the task/event records. Embedding OpenHands' Conversation
runtime would create a second orchestration and persistence authority.

The reusable OpenHands boundary is its replaceable workspace abstraction and
its explicit separation between agent configuration, actions, observations,
and execution environment.

## First integration step

- Added `WorkspaceBackend`, a structural protocol for the filesystem operations
  exposed to workers.
- Kept `Workspace` as the current path-confined local implementation.
- Changed workspace tool registration to depend on the protocol, not the local
  class. An isolated or remote backend can now be added without changing the
  tool registry or worker.
- Added a contract test using an in-memory backend to prove that substitution.

## Boundaries that remain unchanged

- PydanticAI owns the bounded model/tool-call loop inside one worker attempt.
- Alice-Agent owns task scheduling, task state transitions, attempts, events,
  verification, recovery, and durable action journaling.
- ToolExecutor remains the only path from model tool calls to trusted handlers.
- Every tool result is exposed to the model as one structured observation. Write
  observations carry the durable journal action ID; reused receipts are marked
  as replayed, and uncertain side effects remain explicitly `unknown`.
- The same observation shape is used by the PydanticAI and native-provider worker
  adapters, so recovery logic does not depend on which model transport is active.
- The local Workspace is path-confined, but it is not a security sandbox.

## Next concrete reuse

If command execution is added, define it on the workspace contract and provide
an isolated backend separately. Do not expose host shell execution as though a
working-directory restriction were a sandbox. Adapt OpenHands terminal/file
tools only after their direct dependencies and security properties are reviewed.

No OpenHands runtime or package dependency is introduced.
