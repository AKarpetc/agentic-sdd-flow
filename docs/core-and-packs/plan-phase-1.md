# Core and Language Packs — Phase 1 & 1b Implementation Plan

> **For agentic workers:** Implement task-by-task using TDD. Commit and push after every completed task. Russian: [plan-phase-1.ru.md](plan-phase-1.ru.md).

**Goal:** Split `agentic-sdd-flow` into the core plugin (`agentic-sdd-flow`) and the `.NET` language pack (`asf-dotnet`) with project extension points and portable skills export, while keeping 0.2.12 behaviour intact.

**Architecture:** Build all additive core infrastructure first (`check-private-terms.py`, `extensions` schema/config, `resolve.py`, `sync-shared.py`, `connect-extension`, `html-docs`, `export-skills.py`) with full unit tests, then perform the physical split into `plugins/agentic-sdd-flow` and `plugins/asf-dotnet` wired through `.claude-plugin/marketplace.json`.

**Tech Stack:** Python 3.9+ (stdlib `unittest` only), Node.js 22 (workflows & `html-docs`), Bash (`shellcheck`), Claude Code plugin manifests (`claude plugin validate`).

**Spec:** [architecture.md](architecture.md)

## Global Constraints

- Stdlib Python only for plugin scripts and tests (no third-party pip deps).
- Commit format: `<Description> (<type>)` in this repo (no Jira key, no Conventional Commits prefix).
- Public docs come in pairs: `<name>.md` and `<name>.ru.md`.
- Zero employer, client, or private-project terms in the repository.
- Packs never import core code at runtime; shared helpers are synced by `scripts/sync-shared.py` and guarded by a drift test.
- `claude plugin validate` and `python3 -m unittest discover -s tests` must pass after every task.

## Review Focus

- Missing or malformed `.claude/agentic-sdd-flow.json` or legacy `handoffs` key: must fall back safely with a clear deprecation warning, never crash hooks.
- Equal top-priority pack detection or missing pack/agent: `resolve.py` must exit 2 before any agent is dispatched.
- Typo in `extensions` target name: `resolve.py --check` must name the offending key and suggest the closest existing skill/agent/workflow.
- Binary files or missing external denylist in CI: `check-private-terms.py` must skip binaries cleanly and support `--allow-missing` in CI while failing closed locally.
- Third-party or plugin-coupled skill accidentally listed in `distribution.json`: `export-skills.py` must reject it in CI.

---

## Tasks

### Task 1: Private-terms pre-push check
- **Files:** Create `scripts/check-private-terms.py`, `scripts/install-git-hooks.sh`, `tests/test_check_private_terms.py`.
- **Interfaces:**
  - `scan_files(files: list[str], patterns: list[tuple[str, re.Pattern]], root: str) -> list[tuple[str, int, str]]`
  - CLI: `check-private-terms.py [--denylist PATH] [--range BASE..HEAD] [--allow-missing] [FILES...]` — exit 0 clean, 1 match found, 2 denylist missing.
- **Verify:** `python3 -m unittest tests/test_check_private_terms.py -v` and `shellcheck scripts/install-git-hooks.sh`.

### Task 2: JSON Schema and `extensions` support in `asf_config.py`
- **Files:** Create `schemas/agentic-sdd-flow.schema.json`; modify `scripts/asf_config.py`, `tests/test_asf_config.py`.
- **Interfaces:**
  - `extensions_config(cfg: dict) -> tuple[dict, list[str]]` returning normalized `extensions` (`roles`, `extraReviewers`, `finalReview`, `onDone`, `testing`, `texts`, `contracts`) and deprecation warnings when legacy `handoffs` is used.
- **Verify:** `python3 -m unittest tests/test_asf_config.py -v`.

### Task 3: Pack, role, and extension resolver (`bin/resolve.py`)
- **Files:** Create `bin/resolve.py`, `tests/test_resolve.py`.
- **Interfaces:**
  - `parse_pack_tags(text: str) -> list[dict]` parsing `<asf-pack name="..." version="..." manifest="..."/>`.
  - `resolve(project_dir: str, packs: list[dict], repo_cfg: dict, forced_pack: str | None = None) -> dict` returning `{ pack, roles, commands, extensions }`.
  - `check_extensions(project_dir: str, extensions: dict, plugin_dirs: dict[str, str]) -> list[str]` returning actionable errors with nearest-name suggestions (`difflib.get_close_matches`).
  - CLI: `resolve.py --project-dir DIR [--pack NAME] [--packs-dir DIR] [--pack-tags FILE] [--check]` — exit 0 JSON stdout, exit 2 on error.
- **Verify:** `python3 -m unittest tests/test_resolve.py -v`.

### Task 4: Shared gate helper and `scripts/sync-shared.py`
- **Files:** Create `shared/gate_baseline.py`, `scripts/sync-shared.py`, `tests/test_sync_shared.py`.
- **Interfaces:**
  - `filter_new_violations(violations: list[dict], baseline_keys: set[str]) -> list[dict]`
  - CLI: `sync-shared.py [--check]` — copies `shared/` files to each target pack; `--check` exits 1 on drift.
- **Verify:** `python3 -m unittest tests/test_sync_shared.py -v`.

### Task 5: `connect-extension` core skill
- **Files:** Create `skills/connect-extension/SKILL.md`.
- **Interfaces:** Maps a user's "connect X" request to one of `roles`, `finalReview`, `onDone`, `testing`, `texts`, `contracts`, updates `.claude/agentic-sdd-flow.json`, and runs `resolve.py --check`.
- **Verify:** `python3 -m unittest tests/test_manifest.py -v`.

### Task 6: Debrand and move `html-docs` into core
- **Files:** Create `skills/html-docs/` (without `node_modules/`, `.cache/`, `.superpowers/`).
- **Verify:** `cd skills/html-docs/scripts && npm test` (unit tests), `check-private-terms.py`, and `python3 -m unittest tests/test_manifest.py -v`.

### Task 7: Portable skills export (`distribution.json` + `scripts/export-skills.py`)
- **Files:** Create `distribution.json`, `scripts/export-skills.py`, `tests/test_export_skills.py`.
- **Interfaces:**
  - Validates Agent Skills frontmatter (`name` ≤ 64, `description` ≤ 1024, `license`, `metadata.version`), forbids `${CLAUDE_PLUGIN_ROOT}`, `agentic-sdd-flow:`, `asf-*:`, `mcp__`, `Workflow`, rejects third-party skills listed in `THIRD_PARTY_NOTICES.md`, runs denylist check, emits `dist/skills/<name>.zip`.
- **Verify:** `python3 -m unittest tests/test_export_skills.py -v`.

### Task 8: Physical split into `plugins/agentic-sdd-flow` and `plugins/asf-dotnet`
- **Files:** Create `plugins/agentic-sdd-flow/` and `plugins/asf-dotnet/` (with `pack.json`, SessionStart `<asf-pack>` hook, `dependencies` in `plugin.json`); split `rules/CORE-CONTRACT.md` vs `rules/RULES-CONTRACT.md`, `hooks/hooks.json`, `.mcp.json`; generalize `workflows/sdd.js` + `asf-dotnet` aliases; update `.claude-plugin/marketplace.json`, `tests/_paths.py`, `tests/test_manifest.py`, and `.github/workflows/tests.yml`.
- **Verify:** `python3 -m unittest discover -s tests -v`, `shellcheck`, and `claude plugin validate` on `.`, `plugins/agentic-sdd-flow`, and `plugins/asf-dotnet`.
