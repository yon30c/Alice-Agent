# Open-source reuse assessment

This document records source-code reuse reviews for Alice Agent. The goal is to reuse mature implementations where they solve a concrete problem better than a small local implementation. Do not import a whole framework merely because it is popular.

Review date: 2026-12-17

## Findings and decisions

| Project | License checked | Strongest reusable area | Decision |
|---|---|---|---|
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Tool contracts, workspace abstraction, event model, agent execution and server boundaries | Strong reference for autonomous execution. Reviewed source at commit 0662d24ee6b8c26d12dc92043b17aa4f6a2c3e27. Do not adopt the full SDK: current packages require Python >=3.12 and bring a large dependency/runtime surface. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | MIT | Toolsets, browser integration, skills, context pruning and operational recovery | Reuse targeted modules/patterns where dependencies and boundaries fit. Avoid importing the complete application. |
| [Open Deep Research](https://github.com/langchain-ai/open_deep_research) | MIT | Research brief, supervisor/researcher workflow, search-provider integration, evidence compression and report synthesis | Strong reference for a dedicated research capability. Source reviewed at commit 1b7d2e80db9faa586165c60e09096dbbfd483a64. Repository is archived; do not adopt its full runtime. Reimplement/adapt the useful workflow behind Alice Agent's task, tool and artifact contracts. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | Browser automation through Chrome DevTools Protocol and a persistent REPL | Preferred candidate for browser capability. Keep optional because it brings a substantial dependency stack and browser runtime requirements. |
| [OpenClaw](https://github.com/openclaw/openclaw) | Not revalidated in this review | Session persistence, compaction and context lifecycle | Continue architectural review; do not copy code until the exact license and source files are checked. |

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

## Architectural fit

Alice Agent's task graph, durable state, fresh-context-per-subtask rule, bounded retries, verification and side-effect journal remain the orchestration authority.

External components should be integrated behind narrow adapters:

- Research/search components return source-backed findings and artifacts to a task. They do not own Alice Agent's objective graph or completion state.
- Browser and other tools are exposed through the existing tool permission/approval boundary. A third-party library must not bypass the durable journal for side-effecting actions.
- Workspace and execution components may provide isolated execution environments, but task status and recovery remain owned by the persistent store.
- Model/provider integrations must preserve the stateless request contract: each task attempt receives a fresh model context.

## First integration order

1. **Research capability:** source review completed. Implement the narrow research workflow described above, starting with structured source records and a search/read tool adapter. Avoid importing the archived framework.
2. **Execution workspace:** the OpenHands review supports defining a small workspace protocol and later adding an isolated backend. Do not adopt its SDK/server; preserve the Python 3.11 target for now.
3. **Browser capability:** prototype Browser Use as an optional extra. Keep browser installation out of the base package and route consequential actions through Alice Agent's approval and action-journal mechanisms.
4. **Context operations:** review Hermes and OpenClaw implementations for concrete pruning, compaction and recovery code only when a current Alice Agent requirement calls for it.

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
