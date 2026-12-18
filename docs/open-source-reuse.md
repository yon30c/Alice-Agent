# Open-source reuse assessment

This document records source-code reuse reviews for Alice Agent. The goal is to reuse mature implementations where they solve a concrete problem better than a small local implementation. Do not import a whole framework merely because it is popular.

Review date: 2026-12-17

## Findings and decisions

| Project | License checked | Strongest reusable area | Decision |
|---|---|---|---|
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Tool implementations, workspace abstraction, event model, agent execution and server boundaries | Highest-priority source for autonomous execution components. Inspect individual packages before adopting; do not pull in the whole SDK by default. |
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

## Architectural fit

Alice Agent's task graph, durable state, fresh-context-per-subtask rule, bounded retries, verification and side-effect journal remain the orchestration authority.

External components should be integrated behind narrow adapters:

- Research/search components return source-backed findings and artifacts to a task. They do not own Alice Agent's objective graph or completion state.
- Browser and other tools are exposed through the existing tool permission/approval boundary. A third-party library must not bypass the durable journal for side-effecting actions.
- Workspace and execution components may provide isolated execution environments, but task status and recovery remain owned by the persistent store.
- Model/provider integrations must preserve the stateless request contract: each task attempt receives a fresh model context.

## First integration order

1. **Research capability:** source review completed. Implement the narrow research workflow described above, starting with structured source records and a search/read tool adapter. Avoid importing the archived framework.
2. **Browser capability:** prototype Browser Use as an optional extra. Keep browser installation out of the base package and route consequential actions through Alice Agent's approval and action-journal mechanisms.
3. **Execution/tooling:** inspect OpenHands SDK packages individually for reusable tools, workspace abstractions and event patterns. Prefer a small package/module over adopting its entire server stack.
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
