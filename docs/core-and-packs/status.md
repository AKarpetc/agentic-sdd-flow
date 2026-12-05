# Core and language packs — status

**2026-12-05: phase 1 & 1b plan written ([plan-phase-1.md](plan-phase-1.md)), incremental implementation started.** Russian: [status.ru.md](status.ru.md). Target architecture: [architecture.md](architecture.md).

## Decided

- Three layers:
  - **core** (`agentic-sdd-flow`): orchestration, roles, resume, stop report;
  - **language packs**: `asf-dotnet`, `asf-typescript`, `asf-swift`, `asf-python`;
  - **project extensions**: skills, agents and workflows from a consumer repository's `.claude/` or any enabled plugin, wired in through `extensions` in `.claude/agentic-sdd-flow.json`.
- One public repository, one marketplace, several plugins. Each pack depends on the core.
- `asf-dotnet` keeps today's rules contract unchanged.
- Nothing specific to an employer, client or private project goes into this repository. A pre-push check against a denylist kept outside the repository enforces it.
- Public docs come in pairs: `<name>.md` (English) and `<name>.ru.md` (Russian).
- Workflow changes:
  - TDD in one agent per task;
  - resume from a saved run state;
  - parallel waves of independent tasks in worktrees;
  - deterministic sizing;
  - EARS acceptance criteria traced to tests;
  - a quality-gates phase;
  - a stop report in the session only.
- `html-docs` moves into the core. The core also ships the `connect-extension` skill.
- Portable skills: own self-contained skills are exported in the Agent Skills format and published for free, Agensi first ([architecture](architecture.md#portable-skills)).
- 2026-12-05: the docx, pdf and xlsx skills were removed — Anthropic's licence forbids redistributing them.

## Next

1. Plan and do the spikes: cross-plugin agent dispatch from a workflow, a pack tag injected at session start, LSP for TypeScript, Swift and Python.
2. Private-terms pre-push check.
3. `html-docs` in the core.
4. Phase 1: core + `asf-dotnet` with behaviour unchanged, plus extension points. Its benchmark gate runs only when the owner says go.
5. Phase 1b: export of portable skills and the first free skills on Agensi.
6. Then phase 2 (workflow improvements) and the TypeScript, Swift and Python packs.
