# Open-source reuse assessment

This document records the first source-code reuse review for Alice Agent. The goal is to reuse mature implementations where they solve a concrete problem better than a small local implementation. Do not import a whole framework merely because it is popular.

Review date: 2026-12-17

## Findings and decisions

| Project | License checked | Strongest reusable area | Decision |
|---|---|---|---|
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Tool implementations, workspace abstraction, event model, agent execution and server boundaries | Highest-priority source for autonomous execution components. Inspect individual packages before adopting; do not pull in the whole SDK by default. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | MIT | Toolsets, browser integration, skills, context pruning and operational recovery | Reuse targeted modules/patterns where dependencies and boundaries fit. Avoid importing the complete application. |
| [Open Deep Research](https://github.com/langchain-ai/open_deep_research) | MIT | Research brief, supervisor/researcher workflow, search-provider integration, evidence compression and report synthesis | Strong reference and potential source for a dedicated research capability. Repository was archived on 2026-08-21; review dependency health and adapt only the useful parts. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | Browser automation through Chrome DevTools Protocol and a persistent REPL | Preferred candidate for browser capability. Keep optional because it brings a substantial dependency stack and browser runtime requirements. |
| [OpenClaw](https://github.com/openclaw/openclaw) | Not revalidated in this review | Session persistence, compaction and context lifecycle | Continue architectural review; do not copy code until the exact license and source files are checked. |

## Architectural fit

Alice Agent's task graph, durable state, fresh-context-per-subtask rule, bounded retries, verification and side-effect journal remain the orchestration authority.

External components should be integrated behind narrow adapters:

- Research/search components return source-backed findings and artifacts to a task. They do not own Alice Agent's objective graph or completion state.
- Browser and other tools are exposed through the existing tool permission/approval boundary. A third-party library must not bypass the durable journal for side-effecting actions.
- Workspace and execution components may provide isolated execution environments, but task status and recovery remain owned by the persistent store.
- Model/provider integrations must preserve the stateless request contract: each task attempt receives a fresh model context.

## First integration order

1. **Research capability:** inspect the current Open Deep Research workflow and isolate its most reusable research orchestration, search adapters and evidence/report handling. Its MIT license permits reuse subject to preserving the copyright and license notice. Because the repository is archived, pin a reviewed commit and audit dependencies before importing.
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
