# Open-source reuse assessment

This document records source-code reuse reviews for Alice Agent. The goal is to reuse mature implementations where they solve a concrete problem better than a small local implementation. Do not import a whole framework merely because it is popular.

Review date: 2026-12-17

## Findings and decisions

| Project | License checked | Strongest reusable area | Decision |
|---|---|---|---|
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Tool contracts, workspace abstraction, event model, agent execution and server boundaries | Strong reference for autonomous execution. Reviewed source at commit 0662d24ee6b8c26d12dc92043b17aa4f6a2c3e27. Do not adopt the full SDK: current packages require Python >=3.12 and bring a large dependency/runtime surface. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | MIT | Toolsets, browser integration, skills, context pruning and operational recovery | Reuse targeted modules/patterns where dependencies and boundaries fit. Avoid importing the complete application. |
| [Open Deep Research](https://github.com/langchain-ai/open_deep_research) | MIT | Research brief, supervisor/researcher workflow, search-provider integration, evidence compression and report synthesis | Strong reference for a dedicated research capability. Source reviewed at commit 1b7d2e80db9faa586165c60e09096dbbfd483a64. Repository is archived; do not adopt its full runtime. Reimplement/adapt the useful workflow behind Alice Agent's task, tool and artifact contracts. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | CDP browser control, persistent Python REPL, domain guards, browser lifecycle and recovery | Source reviewed at commit 68dd14f0b5203a086dac0f50acee6b3322e4bd7f. Do not adopt its agent/runtime; evaluate browser-harness separately as an optional low-level browser adapter if/when browser capability is implemented. |
| [OpenClaw](https://github.com/openclaw/openclaw) | MIT, checked in LICENSE and package.json | Append-only SQLite transcript, checkpoint compaction, tool-result pruning and recovery guards | Source reviewed at commit d2c150f41f283dbf61ed607a078d6971a3413147. Strong architectural reference; do not import its TypeScript runtime into this Python project. Port only narrowly scoped algorithms if a concrete need appears. |

## Open Deep Research: source-code review

Reviewed upstream files at commit 1b7d2e80db9faa586165c60e09096dbbfd483a64:

- src/open_deep_research/deep_researcher.py
- src/open_deep_research/state.py
- src/open_deep_research/configuration.py
- src/open_deep_research/prompts.py
- src/open_deep_research/utils.py
- pyproject.toml
- LICENSE

### What is worth reusing

1. **Research brief generation.** Convert an informal request into a focused brief that preserves constraints, preferences, scope and source priorities. This is a useful boundary between the user's objective and research execution.
2. **Supervisor/delegate pattern.** A supervisor identifies independent research dimensions, delegates self-contained topics, evaluates returned findings and decides whether more research is needed. Delegated researchers receive standalone instructions rather than depending on another researcher's conversation.
3. **Bounded research loops.** The project limits supervisor iterations, per-researcher tool calls, concurrent researchers and structured-output retries. Alice Agent should preserve the budget concept, but enforce budgets in its own persisted task/runtime layer.
4. **Separate research and synthesis roles.** Search/research, webpage summarization, finding compression and final report writing can use different model configurations. These are useful role boundaries, not a requirement to use four separate models.
5. **Preserve raw material alongside summaries.** The researcher returns both compressed findings and raw notes. This is directionally correct: a report should be traceable to collected source material, not only to a model-generated summary.
6. **Search-provider adapter idea.** Provider selection is isolated from the researcher workflow. Alice Agent can expose search providers as ordinary registered tools, allowing the same research worker to use different backends.

### What should not be copied as-is

- **The LangGraph runtime is too central and too heavy for our current design.** The upstream implementation uses graph state and message reducers as its execution substrate. Alice Agent already has its own task graph, SQLite persistence, fresh-attempt contexts, verifier and durable action journal. Introducing a second orchestration/state authority would duplicate responsibilities.
- **The dependency footprint is excessive for the first research capability.** Its project dependencies include LangGraph, multiple LangChain provider packages, MCP adapters, Tavily, several search/document clients, observability and UI/runtime packages. We should not add this entire dependency set to Alice Agent's base installation.
- **The graph's in-memory state is not our durable task record.** The inspected graph is compiled without a checkpointer in this module. Its messages, notes and research state are graph execution state; they do not replace Alice Agent's persisted task attempts, artifacts, events or recovery rules.
- **Evidence is primarily passed around as text.** Search output is formatted into strings containing titles, URLs and summaries; compression then asks a model to preserve citation references. This can work, but it is weaker than storing each source as a structured artifact with URL, title, retrieval time, provider, content/excerpt and provenance, then referring to stable source IDs in findings.
- **Some error paths are too permissive for our reliability goals.** The supervisor's delegated-research exception handler currently has an unconditional "or True", so any exception ends the research phase. Research tool exceptions are also converted to text observations, and compression may return an error string as if it were a normal result. Alice Agent should classify failures, persist them, retry only when safe and never treat an error string as a successful research deliverable.
- **Its concurrency model is not our first implementation target.** It uses asyncio.gather for delegated researchers and tool calls. Alice Agent's initial research integration should remain sequential; parallelism can come later when persisted independent tasks and resource limits are ready.

### Integration decision

Do **not** vendor the full Open Deep Research package and do **not** add LangGraph/LangChain as mandatory dependencies.

Build a focused research capability that borrows its useful workflow:

1. Turn the objective/task instructions into a research brief.
2. Decompose only when there are genuinely independent research questions; each researcher is a normal Alice Agent child task with a fresh context.
3. Expose search and page retrieval through the existing ToolRegistry and permission/journal boundary.
4. Store source records and extracted evidence as durable artifacts with stable IDs and provenance.
5. Have a bounded synthesis step produce findings that cite those source IDs.
6. Verify that claims have supporting sources and that referenced sources exist before marking the research task complete.
7. Produce the final report as an artifact; Alice Agent remains responsible for task status, retries, recovery and completion.

The upstream code is MIT licensed. If substantial source code is copied in a future change, include the LangChain copyright and full MIT notice with the copied portion and record the exact source path and commit. The current decision is to adapt the workflow, not copy substantial code.

## OpenHands Software Agent SDK: source-code review

Reviewed the modular Python SDK at commit 0662d24ee6b8c26d12dc92043b17aa4f6a2c3e27 (2026-12-17). License: MIT, copyright OpenHands contributors. Relevant source areas inspected:

- openhands-sdk/openhands/sdk/agent/base.py and agent.py
- openhands-sdk/openhands/sdk/tool/tool.py
- openhands-sdk/openhands/sdk/workspace/base.py and workspace/local.py
- openhands-sdk/openhands/sdk/conversation/event_store.py and conversation/impl/local_conversation.py
- openhands-tools/openhands/tools/terminal/
- openhands-tools/openhands/tools/file_editor/
- openhands-workspace/openhands/workspace/docker/
- Package pyproject.toml files for SDK, tools and workspace

### What is worth reusing

1. **Workspace as a replaceable execution boundary.** The BaseWorkspace contract separates command execution and file operations from the agent. Local and Docker-backed implementations satisfy the same abstraction. This is a strong pattern for Alice-Agent: tasks should address a workspace interface, not assume commands run on the host.
2. **Structured tool contracts.** ToolDefinition separates the action schema, executor, observation schema and tool metadata. Pydantic-backed actions and JSON Schema validation are mature ideas worth adopting. Alice-Agent already has a lean equivalent in ToolDefinition/ToolExecutor, so this is a reference rather than a reason to replace our registry.
3. **Event-sourced conversation runtime.** OpenHands records actions, observations, messages, errors and state transitions as typed events, with an event log and file-backed persistence. This gives excellent inspectability and replay-oriented diagnostics. Alice-Agent already persists task events and action journal records, so adopt only event ideas that improve auditability; do not replace SQLite task state with a conversation transcript.
4. **Tool safety metadata.** Tool annotations, risk classification and confirmation/security hooks make tool behavior explicit. Our READ_ONLY/WRITE/DESTRUCTIVE permissions and explicit approval are a simpler starting point. The useful lesson is to keep risk and side-effect semantics attached to tool definitions, not hidden in prompts.
5. **Mature terminal and file tools.** The terminal implementation handles process sessions, timeouts and platform differences. The file editor has explicit operations, structured observations, path restrictions and diff-oriented feedback. These are good candidates for selective adaptation if our own tool implementations become inadequate.
6. **Agent configuration separated from execution.** AgentBase describes an agent as configuration, while conversation/runtime objects manage the live execution. This separation is useful, although Alice-Agent should keep each task attempt's model context genuinely fresh and avoid carrying a conversation object across child tasks.

### What should not be copied as-is

- **Python compatibility mismatch.** At the reviewed commit, the SDK, tools and workspace packages all declare Python >=3.12. Alice-Agent currently targets Python 3.11+. Adopting the packages directly would raise our minimum Python version.
- **Large mandatory dependency surface.** The SDK package itself depends on LiteLLM, FastMCP, Pydantic, HTTPX, JSON Schema, image handling, telemetry and other libraries. The tools package adds browser-use, tree-sitter, tmux and more. Workspace support pulls in agent-server and container infrastructure. This is not a small utility dependency.
- **A second conversation runtime would duplicate our core.** OpenHands Conversation owns iterative agent execution, event history, cancellation, context condensation, MCP lifecycle and tool dispatch. Alice-Agent already owns task decomposition, attempts, persistence, retries, verification and recovery. We should not embed one conversation runtime inside another.
- **The SDK assumes a broad software-engineering agent.** Its default tool ecosystem and prompt/context machinery are optimized for code workspaces. Alice-Agent needs general autonomous execution and research; software tools should be optional capabilities, not the agent's identity.
- **Local workspace execution is not a security sandbox.** LocalWorkspace runs commands directly on the host. For untrusted or destructive work, use a genuinely isolated workspace and explicit policy; do not treat a working-directory parameter as a security boundary.
- **The Docker workspace is coupled to the OpenHands Agent Server.** It provisions an agent-server container and communicates through its API. Reusing it alone would pull in much of the server architecture and would not give Alice-Agent a clean lightweight sandbox.

### Integration decision

Do **not** add openhands-sdk, openhands-tools or openhands-workspace as dependencies, and do not vendor their full agent/conversation runtime.

Keep Alice-Agent's existing task graph, fresh-context worker, verifier, tool approval and durable side-effect journal. Improve selectively:

1. Preserve the current small ToolDefinition/ToolExecutor protocol; consider stronger JSON Schema validation and richer tool metadata only where actual tool requirements justify it.
2. Introduce a narrow Workspace protocol when the first real command/file tools are implemented: execute command, read/write files, list files, and close/cleanup. Keep host-local execution clearly marked unsafe/unisolated.
3. Make a Docker or other isolated workspace an optional backend later, independent of the OpenHands Agent Server. Its lifecycle and resource limits must be persisted/controlled by Alice-Agent.
4. Consider adapting individual terminal/file-editor implementations only after checking their direct imports, license notices, platform assumptions and security behavior. Do not copy broad utility modules with hidden transitive dependencies.
5. Keep typed task/tool events and the action journal as our audit trail; never replay a side-effecting tool call merely because an event stream is replayed.

No substantial OpenHands source code is copied by this review. If code is copied later, preserve the OpenHands MIT notice and record exact source paths and commit.


## Hermes Agent: focused source review

Reviewed upstream repository `NousResearch/hermes-agent` at commit `a371f1070e0bd5481252f9f41a273214b942b038` (2026-12-18 UTC; current upstream `main` at review time). The repository's LICENSE contains the MIT license, copyright Nous Research (2025), plus an explicit notice that forks must not reuse Nous Research's Google OAuth client credentials. The MIT license applies to source code; it does not grant rights to reuse those registered OAuth credentials.

Inspected these implementation areas:

- `agent/tool_executor.py` and `agent/tool_dispatch_helpers.py`
- `agent/retry_utils.py` and `agent/error_classifier.py`
- `agent/context_compressor_prune.py` and `agent/context_compressor_summary.py`
- `agent/skill_utils.py` and `agent/skill_preprocessing.py`
- `pyproject.toml` and `LICENSE`

### What is worth reusing

1. **Context pruning preserves action meaning, not just token count.** The pruning implementation distinguishes the active turn from old history, avoids pruning the current in-progress turn, and treats unread tool output specially. For large unread outputs it keeps a head/tail excerpt and explicitly tells the model to retrieve the remainder rather than rerun the tool. Tool-specific stubs preserve useful outcome details (for example terminal exit status and a failure's last output line). This is a valuable pattern for Alice Agent's future long-running research/execution workers: compress old observations without erasing evidence needed to decide what has already happened.
2. **Retry-After parsing is a useful small utility.** `agent/retry_utils.py` handles numeric and HTTP-date Retry-After values, provider quota reset text, and jittered delays. Alice Agent should eventually honor standard Retry-After headers and use bounded jitter for transient provider/tool failures. The provider-specific quota grammar table is much broader than our current needs; adapt only the generic parser/backoff behavior if a real HTTP provider requires it.
3. **Error classification drives recovery policy.** `agent/error_classifier.py` maps failures to a structured reason plus explicit hints (retry, compress, rotate credential, fallback). The important idea is to classify once and let the runtime choose a bounded recovery action, rather than repeatedly matching error strings in different layers. Alice Agent already has attempt persistence and error categories; a small typed classification layer may be useful when multiple real providers/tools arrive.
4. **Skills use progressive disclosure.** `skill_utils.py` supports metadata/frontmatter, platform and environment relevance checks, excludes support directories from discovery, and keeps references/templates/assets/scripts available for explicit loading. This is a good pattern if Alice Agent later gains reusable capability packages: list concise metadata first, load detailed instructions or supporting files only when a task selects that capability.
5. **The source demonstrates operational hardening learned from failures.** The implementation contains explicit handling for stale compression attempts, cancellation rollback, unread tool results, bounded waits and provider-specific recovery. These are useful engineering lessons, but many are tightly coupled to Hermes' large runtime and should not be copied as isolated snippets without their surrounding invariants.

### What should not be copied as-is

- **The tool executor is deeply coupled to Hermes.** `tool_executor.py` imports its display layer, session persistence, context compressor, plugin hooks, terminal backends, approval system, result budgets, observability and other application services. It is not a reusable standalone dispatcher. Its parallel batch machinery is also much broader than Alice Agent's current sequential runtime.
- **Do not import Hermes' tool execution path around our safety boundary.** Alice Agent's ToolExecutor and durable action journal must remain authoritative. Any future third-party tool must be wrapped so write/destructive calls require explicit approval, a persisted invocation before execution, and reconciliation after an uncertain outcome. A library's own approval prompt or retry behavior is not a substitute.
- **Skills can execute shell commands during preprocessing.** `skill_preprocessing.py` expands inline `!\x60command\x60` snippets by invoking Bash with a timeout and output cap. It includes a host-feature refusal check and a provenance-sensitive restriction for community-installed skills, but this is still executable content. We must not adopt automatic shell expansion for arbitrary downloaded/user-provided skill text. If skill packages are introduced, treat their content as untrusted data; executable scripts should require explicit capability policy and run inside an isolated workspace.
- **The skill system is part of a much larger product.** Skill discovery/configuration depends on Hermes paths, profile state, hub lock files, app/tool registration and environment detection. Reuse the metadata/progressive-disclosure concept, not the complete subsystem.
- **Context compression is not a drop-in memory/task store.** The pruning and summary code assumes Hermes chat-message shapes, tool names, provider cache behavior, telemetry and session persistence. Alice Agent's durable source of truth remains its task graph, artifacts, events and action journal. A summary must never replace a completed task result or action receipt.
- **The dependency manifest is intentionally large and platform-aware.** The project supports Python >=3.11,<3.15, but its main install has a broad application dependency set and many optional/runtime-specific components. Do not add Hermes Agent as a dependency; it would bring an entire agent application and duplicate our runtime.

### Integration decision

Do **not** add Hermes Agent as a dependency and do **not** vendor its tool executor, context compressor or skill subsystem.

Carry forward these targeted design decisions:

1. When real HTTP providers are added, honor Retry-After and use capped jittered backoff for transient failures; persist attempt classification and never retry side effects automatically.
2. Keep tool-result pruning deterministic where possible. Preserve the active task/attempt's evidence, retain concise outcome stubs, and provide a stable artifact/source reference for retrieving full output. Never prune away the only record that a side effect occurred.
3. Introduce skill-like capability packages only when there is a concrete need. Start with metadata and progressive loading of instruction/reference files; do not auto-run inline shell snippets from skill text.
4. Keep failure classification structured and small. Map categories to explicit allowed recovery actions owned by SequentialRunner/SQLiteStore.
5. Retain sequential tool execution in the first version. Consider parallel read-only calls only after tool independence, resource limits and result persistence are explicit.

No Hermes source code is copied and no dependency is added by this review. If substantial source is copied later, preserve the Nous Research MIT copyright/license notice and record the exact upstream path and commit. Never reuse Nous Research's registered Google OAuth client credentials.


## Browser Use: source-code review

Reviewed upstream `browser-use/browser-use` at commit `68dd14f0b5203a086dac0f50acee6b3322e4bd7f` (2026-12-16). License: MIT, copyright Gregor Zunic (2024). The reviewed release is version 1.0.12 and supports Python >=3.11. Also inspected its direct browser infrastructure dependency, `browser-use/browser-harness`, at commit `7e378be413d4d16eefd72b7592453b8d5cafea17`; it is separately MIT licensed, copyright Browser Use (2026).

Reviewed source and tests:

- `browser_use/agent/service.py`, `browser_use/agent/loop.py`, `browser_use/agent/prompt.py`
- `browser_use/browser/browser.py`, `browser_use/browser/local.py`
- `browser_use/domains.py`, `browser_use/tools.py`, `browser_use/auth.py`, `browser_use/exceptions.py`
- `browser_use/repl/session.py`, `browser_use/repl/worker.py`
- `tests/ci/test_domains.py`, `tests/ci/test_rate_limit.py`
- `pyproject.toml`, `MIGRATING.md`, `LICENSE`
- `browser-harness/pyproject.toml` and `LICENSE`

### Important version/architecture finding

Browser Use 1.0 is a major engine replacement, not merely a small Playwright/CDP helper. Its agent writes Python into a persistent REPL and controls the browser through browser-harness helpers and raw CDP, with Pydantic AI providing the model/tool loop. Its defaults also changed: `Browser()` now creates a Browser Use Cloud browser; a local browser must be requested explicitly (for example `Browser('chromium')`). The cloud path uses Browser Use's hosted browser service and API key. This is materially different from the older 0.x DOM-action architecture and from the lightweight CDP adapter we would want.

### What is worth reusing

1. **Browser lifecycle and process recovery.** `Browser` owns startup, attachment, daemon lifecycle, download collection and cleanup. It handles late cloud startup, dead browser daemons, cancellation and shutdown. The lower-level `browser-harness` daemon is the most interesting candidate for a future browser adapter because it separates CDP transport/process management from Browser Use's model loop.
2. **Domain matching is security-conscious.** `domains.py` canonicalizes hosts using browser-compatible URL rules, IDNA and IP parsing; it handles user-info tricks, path traversal segments, ports, schemes and lookalike domains. `test_domains.py` contains substantial regression coverage for these edge cases. If Alice-Agent later needs domain allowlists, use this as a reference or adapt the small matcher with its tests.
3. **Multiple enforcement layers are better than a prompt-only rule.** Browser Use checks navigation in REPL helpers, blocks main-frame navigations through a CDP Fetch guard, and sweeps tabs after each cell. The implementation explicitly documents that this is a guard for an aligned model, not a sandbox.
4. **Persistent REPL restart behavior is operationally thoughtful.** A cell runs in a child process so a hung cell can be killed. Restarting the worker loses Python variables but preserves files, checkpoints and browser state. Cell output is capped, partial output is retained on disk, the worker environment is allowlisted, and the local IPC uses a random token. These are useful patterns for an optional isolated browser worker, though the REPL itself is not safe isolation.
5. **Browser sessions can survive inference failures without replaying actions.** The latest rate-limit fix counts SDK retries against a bounded per-inference budget, respects Retry-After and opt-outs, and retries the failed inference while retaining browser session/tool history. The regression tests assert that a tool action is executed exactly once during a rate-limit burst. This aligns with Alice-Agent's no-blind-replay rule.
6. **Result delivery and judging are explicit.** Browser Use has a delivery-only final turn and an optional separate judge that evaluates the run against task criteria. This reinforces our existing distinction between execution and verification, but the judge should not replace Alice-Agent's persisted verifier or objective completion rules.

### What should not be copied as-is

- **Do not embed its agent loop or persistent Python REPL.** The REPL executes model-authored Python and exposes browser helpers, filesystem access and networking. It is a powerful execution environment, not a narrow browser tool. Embedding it would introduce another agent runtime and weaken the boundary around our ToolExecutor and task-attempt model.
- **Its domain rules are not a security sandbox.** The source explicitly states that subresources (fetches, images and iframes) are not filtered and Python networking is outside the browser guard. Model-written Python can read local files and secret values; screenshots, page JavaScript, cloud live view and recordings can expose typed secrets. Domain allowlists are useful defense-in-depth, not containment.
- **Do not pass user browser profiles or credentials to an untrusted model worker.** Browser('chrome') can attach to a real user's Chrome, and browser profiles carry authenticated sessions. Any future integration must use a dedicated profile/workspace with explicit user consent and must never expose raw cookies or browser storage to model context.
- **The browser action model is not compatible with our safety journal by default.** Browser actions are Python/CDP calls inside a cell, not individually registered ToolExecutor calls. We cannot reliably approve, journal, reconcile or deduplicate each consequential action from an opaque Python cell. A browser integration must expose narrow typed actions (navigate, inspect, click, fill, download, etc.) through Alice-Agent's own ToolRegistry and journal, or explicitly classify the entire REPL as a separately approved high-risk capability with strict containment.
- **The package brings a second agent and a large dependency set.** Browser Use 1.0.12 depends on browser-harness, Pydantic, Pydantic AI with multiple provider extras, Google GenAI, Pillow, MCP, dotenv, pricing and other packages. It would duplicate our model provider, tool loop, context handling and runtime.
- **Cloud is the default and may incur service/API costs.** We would have to explicitly choose local Chromium and verify the exact runtime behavior. We should not accidentally introduce a hosted browser, API key requirement, cloud profile or usage billing into Alice-Agent.
- **The current package's custom action API is not a thin extension point.** Its custom tools are Pydantic AI tools inside its own model loop; they do not naturally delegate execution to our ToolExecutor or durable journal.

### Integration decision

Do **not** add `browser-use` as a dependency and do **not** vendor its Agent, REPL or Python execution engine.

Keep these options open for a future browser capability:

1. **First choice for further technical evaluation: browser-harness as an optional low-level CDP adapter.** It is separately MIT licensed and has a narrower purpose, but still brings `cdp-use`, `fetch-use`, Pillow and WebSockets. Before adoption, inspect its daemon authentication, process isolation, CDP command surface, local profile handling and exact transitive licenses at a pinned commit.
2. **Alternative: a small native CDP adapter.** If the requirements remain limited to navigation, DOM/accessibility inspection, screenshots and a handful of interactions, a focused adapter may be simpler than adopting either full package.
3. Keep browser operations as typed Alice-Agent tools. Read-only inspection can be READ_ONLY; clicks/fills/submissions/downloads must be classified by their real side effects and routed through approval and the durable action journal. Do not treat every click as harmless.
4. Use a dedicated browser profile and isolated workspace. Domain allowlists and IP restrictions are defense-in-depth; network egress restrictions and process/container isolation must be enforced outside the model.
5. Persist browser observations and downloaded files as task artifacts with provenance. A restarted browser worker must recover from persisted state and must never blindly replay a consequential action.

No Browser Use or browser-harness source code is copied and no dependency is added by this review. If code is copied later, preserve the applicable MIT notice and record the exact source path and commit. Browser Use's own hosted service, credentials, API terms and external sites are separate from the open-source license.

## OpenClaw: session persistence, compaction and recovery review

Reviewed upstream openclaw/openclaw at commit d2c150f41f283dbf61ed607a078d6971a3413147 (the inspected main head). The repository LICENSE and package.json both identify MIT; the license notice names OpenClaw Foundation (2026). The review covered:

- docs/concepts/compaction.md and docs/concepts/session-pruning.md
- docs/reference/session-management-compaction/store.md, schema.md, compaction.md, maintenance.md, and housekeeping.md
- docs/reference/transcript-hygiene.md
- src/agents/compaction-planning.ts, compaction-replay.ts, compaction-usage.ts, context-pressure.ts, and context-window-guard.ts
- src/agents/embedded-agent-runner/compact.ts, compact.runtime.ts, history.ts, and replay-history.ts
- src/config/sessions/session-accessor.sqlite-compaction.ts, session-accessor.sqlite-compaction-runtime.ts, session-accessor.sqlite-active-context.ts, and session-accessor.sqlite-active-events.ts
- src/auto-reply/reply/history.ts and agent-runner-context-recovery.ts
- LICENSE and package.json

### What is worth reusing

1. **Separate mutable session metadata from the durable transcript.** OpenClaw stores the current session mapping/counters separately from append-only transcript events. The transcript is tree-structured, with parent links and an active branch. This separates mutable routing/counters from the historical record.
2. **Compaction is a durable context projection, not transcript deletion.** A checkpoint is appended to the transcript with a cut-point (firstKeptEntryId); later model requests use that checkpoint plus the retained tail. The full history remains available for exact lookup. This matches Alice-Agent's principle that durable state/artifacts outlive any model context.
3. **Preserve exact evidence and provenance in checkpoints.** The checkpoint has fixed sections for goal, pending asks, in-progress work, next steps, completed work, decisions, constraints, exact identifiers and unverified claims. User messages can be quoted verbatim and cited by message identity. Previous checkpoints are updated while retaining unchanged information; old completed items are the first candidates for removal when the budget is exceeded.
4. **Protect structural boundaries.** The compaction cut point is adjusted so assistant tool calls remain paired with their results. The retained tail is not summarized. If the active branch changes or earlier history is edited while a checkpoint is being generated, the stale checkpoint is rejected rather than applied.
5. **Prune tool output without destroying the source record.** Session pruning changes a model-facing projection, not the original transcript. It keeps the first/last portions of large results, can replace very old results with explicit placeholders, and persists projection deltas/checkpoints so the same bytes are replayed after restart. It protects the current turn and recent assistant turns.
6. **Recover only at safe boundaries.** Context maintenance waits for active tool work to settle. The runtime checks pending calls, started/completed tool lifecycle counts, asynchronous activity, parked runs and approval prompts before treating a boundary as safe. Overflow recovery compacts once and retries once; a second failure is surfaced rather than entering an unbounded loop.
7. **Make transcript writes conditional on ownership.** The SQLite compaction append checks the selected session/store identity and writer/lifecycle fences, then appends the checkpoint and updates session metadata in a transaction. This protects against stale workers writing into a replaced or superseded session.
8. **Keep replay sanitization provider-specific and non-destructive.** Stored transcript events remain authoritative; provider-specific tool-call repair, ordering and unsupported-content cleanup are applied to the outbound model projection. Failed attempts retain their original diagnostic facts even when incomplete frames are omitted from replay.

### What should not be copied as-is

- **The implementation is TypeScript/Node, not Python.** Its modules depend on OpenClaw-specific runtime types, plugin lifecycle, provider adapters, session controllers, worker ownership and database abstractions. Directly importing those modules is not compatible with Alice-Agent's Python 3.11+ runtime.
- **The session subsystem is far beyond our current scope.** It includes multiple SQLite schemas, transcript projections, branch/fork semantics, background workers, cold storage, archives, migration compatibility, provider-specific replay and extensive lifecycle fencing. Recreating this whole subsystem would be needless complexity for our task runner.
- **Do not copy the full compaction runtime.** It coordinates model selection/fallback, plugin hooks, authentication, CLI backends, context engines, session ownership, cancellation, metrics and provider-specific behavior. Alice-Agent needs a small checkpoint operation over its own task/artifact/event model, not a second chat-session runtime.
- **Do not conflate chat history with task state.** OpenClaw's transcript reconstructs a conversation. Alice-Agent's authoritative records are objectives, task dependencies, attempts, artifacts, events and the side-effect journal. A checkpoint can help a future task understand context, but it must never replace a completed task result or action receipt.
- **Its thresholds are product-specific.** Token percentages, history byte/entry limits, cache-TTL pruning, model-specific behavior and retention policies are tuned for a multi-channel chat gateway. They should not be copied as universal defaults for independent task attempts.
- **MIT does not remove attribution obligations.** Any substantial code copied from OpenClaw must retain its copyright and full MIT notice. Dependencies and separately hosted services still require their own license/terms review.

### Integration decision

Do **not** add OpenClaw as a dependency and do **not** port its session store, gateway, provider replay or compaction runtime wholesale.

Carry forward these focused design decisions:

1. Keep task state and conversation/context artifacts separate. Alice-Agent's SQLite task graph and action journal remain the source of truth.
2. If task context eventually needs compaction, store a versioned checkpoint as a separate artifact/event with explicit source IDs and a bounded retained tail. Never delete the underlying task results or evidence to make room.
3. Preserve tool-call/result pairing and side-effect receipts whenever context is shortened. Large outputs should become durable artifacts with concise excerpts and stable retrieval references, not disappear.
4. Run context maintenance only between settled tool batches. Never compact/retry while a consequential action has an unknown outcome or while an approval/async operation is active.
5. Use bounded recovery: one safe compaction/retry attempt, then surface a typed failure for the planner to handle.
6. Add ownership/version checks around persistence so a stale worker cannot overwrite a newer task/session state.
7. Apply provider-specific normalization only to the model request projection; preserve original persisted records for audit and recovery.

No OpenClaw source code is copied and no dependency is added by this review. Its MIT license permits reuse subject to preserving the required notice; a future code-copy decision should identify exact files and include the OpenClaw Foundation copyright/license notice. The current choice is to port a few algorithms only if implementation needs justify the translation to Python.

## Architectural fit

Alice Agent's task graph, durable state, fresh-context-per-subtask rule, bounded retries, verification and side-effect journal remain the orchestration authority.

External components should be integrated behind narrow adapters:

- Research/search components return source-backed findings and artifacts to a task. They do not own Alice Agent's objective graph or completion state.
- Browser and other tools are exposed through the existing tool permission/approval boundary. A third-party library must not bypass the durable journal for side-effecting actions.
- Workspace and execution components may provide isolated execution environments, but task status and recovery remain owned by the persistent store.
- Model/provider integrations must preserve the stateless request contract: each task attempt receives a fresh model context.

## Consolidated implementation decisions

The source reviews are complete enough to stop broad framework-shopping and return to implementation. The goal is not to reproduce any upstream agent; it is to combine the useful, compatible components behind Alice Agent's existing contracts.

### Keep as the non-negotiable core

- Objective/task graph, dependency scheduler and recursive decomposition.
- Fresh model context for every planner, worker, verifier and synthesis invocation.
- SQLite persistence for tasks, attempts, events, artifacts and side-effect journal.
- Explicit tool registry, application-owned approvals and reconciliation of uncertain actions.
- Verification before a task or objective is marked complete.
- Sequential execution for the first reliable end-to-end milestone.

No reviewed project should replace these responsibilities or introduce a second orchestrator.

### Adopt selectively from the reviews

| Capability | Reuse decision | Where it belongs |
|---|---|---|
| Research workflow | Adapt Open Deep Research's brief → independent research questions → evidence collection → synthesis flow. Do not import its archived LangGraph runtime. | A research capability built from ordinary child tasks and artifacts. |
| Structured evidence | Keep raw source records and extracted evidence separately from model summaries; use stable source IDs and provenance. | Artifact/source layer, consumed by research and verifier tasks. |
| Workspace abstraction | Adopt OpenHands' narrow workspace boundary; evaluate terminal/file implementations only when real tools are introduced. | Optional workspace adapter, with local execution explicitly marked unisolated. |
| Browser control | Evaluate browser-harness versus a small native CDP adapter only when browser work is scheduled. Do not embed Browser Use's agent or Python REPL. | Optional browser adapter exposing typed tools through ToolRegistry and ActionJournal. |
| Context/checkpointing | Adapt OpenClaw's durable checkpoint + retained tail and Hermes' evidence-aware pruning patterns when task context actually needs compaction. | Context Builder and artifact projection; never replace durable task results or action receipts. |
| Retry/error policy | Use structured failure categories and bounded, jittered Retry-After handling for real remote providers. Never automatically replay side effects. | Provider/tool adapter plus orchestrator recovery policy. |
| Skills/capabilities | If reusable capability packages become necessary, use metadata-first progressive disclosure. Never execute downloaded skill text or embedded shell snippets implicitly. | Capability registry, later milestone. |

### Implementation sequence

1. **Close the core foundation with an end-to-end acceptance milestone.** Exercise objective creation → recursive decomposition → fresh-context child execution → persisted artifacts → verification → parent assembly → final synthesis. Include restart/recovery cases and action-journal uncertainty. Fix actual failures before expanding features.
2. **Build the research vertical slice.** Add structured source/evidence artifacts and narrow search/read tool contracts. Then implement brief generation, independent research child tasks, source-backed synthesis and claim/source verification. Keep the first version sequential.
3. **Add a workspace boundary when execution tools are needed.** Start with a minimal protocol and a clearly unsafe local backend for trusted development. Add a genuinely isolated backend before allowing untrusted code or destructive host operations.
4. **Add browser automation only for a concrete use case.** Choose between browser-harness and a small CDP adapter based on an isolated prototype; keep every consequential browser action visible to Alice Agent's permission and journal layer.
5. **Add context compaction only after measured pressure exists.** Preserve original artifacts/events, checkpoint source IDs and a bounded recent tail; reject stale checkpoints and compact only at safe task/tool boundaries.
6. **Add optional parallelism and capability packages last.** First prove independent task scheduling, resource limits, cancellation and durable recovery. Do not introduce a swarm architecture.

### Immediate next implementation target

Start with the **research source/evidence contract**, not a new framework. Inspect the current artifact/store APIs, then define the smallest structured record that captures source ID, canonical URL, title, retrieval timestamp, provider, content or durable content reference, excerpt, and provenance. Add a focused search/read tool adapter only after this record can be persisted and retrieved. This is the foundation needed to make Deep Research auditable and reusable by normal child tasks.

## Reuse checklist

Before copying or adding a dependency:

- Record the upstream repository, exact source path and reviewed commit/tag.
- Preserve copyright and license notices for copied substantial code; retain the upstream LICENSE where required.
- Check licenses of transitive dependencies separately.
- Prefer optional extras for heavy capabilities (browser, research providers, remote execution).
- Adapt interfaces at the boundary; do not let an upstream framework take ownership of Alice Agent's task state or safety journal.
- Add focused tests around the adapter and failure boundaries.
- Record local modifications so upstream fixes can be reviewed and ported later.

## Important constraint

MIT licensing on the repositories listed above permits commercial use, modification and redistribution, subject to its notice condition. This is a technical reuse assessment, not legal advice. A repository's license does not automatically cover separately installed dependencies, hosted services, browser targets or external APIs.
