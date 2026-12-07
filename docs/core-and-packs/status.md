# Core and language packs — status

**2026-12-07: phase 1 tasks 1–7 done; next is the physical split (task 8).** Russian: [status.ru.md](status.ru.md). Target architecture: [architecture.md](architecture.md).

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

## Next

1. Spikes: cross-plugin agent dispatch from a workflow, pack tag injected at session start, `dependencies` in `plugin.json`.
2. Physical split into `plugins/agentic-sdd-flow` (core) and `plugins/asf-dotnet` (pack), updating `marketplace.json`, rules, hooks, workflows, and tests.
3. Phase 1 benchmark gate (runs only when the owner says go).
4. Publish the first free portable skills on Agensi (phase 1b).
5. Phase 2 (workflow improvements) and the TypeScript, Swift and Python packs.
