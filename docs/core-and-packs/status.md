# Core and language packs — status

**2026-12-07: phase 1 done in code (tasks 1–8): the repository is a marketplace of the core 0.3.0 and asf-dotnet 0.3.0; the benchmark gate is not run yet.** Russian: [status.ru.md](status.ru.md). Target architecture: [architecture.md](architecture.md).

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

## Done (2026-12-05)

- Phase 1 & 1b plan written: [plan-phase-1.md](plan-phase-1.md).
- Private-terms pre-push check: `scripts/check-private-terms.py`, `scripts/install-git-hooks.sh`, unit tests.
- Config schema (`schemas/agentic-sdd-flow.schema.json`) and `extensions` support in `scripts/asf_config.py` (with `handoffs` deprecation warning).
- Pack/role/extension resolver `bin/resolve.py` (`--check` with nearest-name suggestions, exit 2 on missing/ambiguous pack or missing role).
- Shared gate helper `shared/gate_baseline.py` and `scripts/sync-shared.py` drift check.
- `skills/connect-extension/SKILL.md`.
- Portable skills export: `distribution.json` and `scripts/export-skills.py` (Agent Skills validation, plugin-coupling & third-party checks, zip export).

## Done (2026-12-07)

- `html-docs` in the core (`skills/html-docs/`): no private terms, the docs root comes from `HTML_DOCS_ROOT` or `docs` under the cwd, scripts run from `${CLAUDE_PLUGIN_ROOT}`.
- Spikes on Claude Code 2.1.332, two throwaway plugins:
  - a workflow of plugin A dispatches `B:<agent>` with a schema and gets its result;
  - a pack's SessionStart and SubagentStart hooks inject `<asf-pack … manifest="${CLAUDE_PLUGIN_ROOT}/pack.json"/>` with the path expanded; the main session, an `Agent` subagent and a workflow agent all see it;
  - `"dependencies": ["<core>"]` in the pack's `plugin.json`: installing the pack from a marketplace installs the core too.
- Task 8, physical split: `plugins/agentic-sdd-flow` (core) and `plugins/asf-dotnet` (pack, `dependencies` on the core, `pack.json`); the 0.2.12 contract split into `CORE-CONTRACT.md` and the pack's `RULES-CONTRACT.md` with a test that keeps every line once; `sdd.js` takes `args.roles`, `asf-dotnet:dotnet-sdd` is generated from it by `scripts/sync-shared.py`; the core `feature` skill resolves the pack and hands over to `dotnet-feature`; Roslyn MCP in the pack, database MCP in the core.
- LSP spike: `lspServers` in a plugin gives the model the `LSP` tool for TypeScript, Python and Swift. Cross-file references do not work out of the box (TypeScript does not find `tsserver`, pyright returns only the definition, sourcekit-lsp returns nothing); each pack has to configure its server.

## Next

1. Phase 1 benchmark gate T1, T5, T6 (runs only when the owner says go), then tags `agentic-sdd-flow--v0.3.0` and `asf-dotnet--v0.3.0` and the merge into main by the owner.
2. A home for keyed hand-offs (`review-environment`, `alerts`, …): `extensions` has none, so `handoffs` is still read.
3. Publish the first free portable skills on Agensi (phase 1b).
4. Phase 2 (workflow improvements: the workflows still carry .NET wording in their prompts), then the TypeScript, Swift and Python packs with per-language LSP setup.
