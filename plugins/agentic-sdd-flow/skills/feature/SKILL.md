---
name: feature
description: >
  Language-agnostic entry point for plan-driven feature work: resolves the language pack for the
  project (asf-dotnet, …), checks the project's extensions, then hands over to the pack's entry skill,
  which sizes the change and runs its route. Use for "implement feature PROJ-123 …", "do task PROJ-123",
  "/feature PROJ-123 <description>" when the language is not named.
---

# feature

`/agentic-sdd-flow:feature <TASK-KEY> <description> [--pack <name>] [--project <dir>]`

1. Resolve the pack from the project directory (default: the repository root), passing the
   `<asf-pack …/>` tags in your context:
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/bin/resolve.py" --project-dir <dir> --check \
     --pack-tag '<asf-pack … />' [--pack <name>]
   ```
   Exit 2 prints `ERROR: …` lines: no pack matched, two packs tie, a role agent is missing, or an
   `extensions` reference is wrong. Show them to the user and stop; for a tie, ask which pack and rerun
   with `--pack`. No `<asf-pack>` tag in context means no language pack is enabled: name the packs
   (`asf-dotnet`) and stop.
2. Read `pack.root`/`pack.json`: `entrySkill` is the pack's entry skill, `roles` its agents.
3. Load the entry skill and follow it with the same arguments (`--tier`, `--resume` included), handing it the
   whole resolve output: `coreRoot` (this plugin's root, for `bin/size.py` and `bin/trace.py`), `packRoot`,
   `pack.manifest` (the sizing script reads the pack's risk globs from it), `routing` (`maxAutoTier` caps the
   sizing) and `workflowArgs` — `coreRoot`, `packRoot`, `roles`, `text`, `commands`, `acTag`, `testGlobs`, `risk`,
   `packMaxParallel`, and `maxParallel`, `gateMinutes`, `stages` and `extensions` when the repository sets them — which
   the entry skill spreads into every workflow call. The entry skill's report offers `testing`,
   `finalReview` and `onDone`, and writes text for people through `texts`. The entry skill owns sizing, the
   route, the run state, the active-pack mark (`resolve.py --mark-active` / `--clear-active`) and the stop report.
4. Print the resolve `warnings` (for example a top-level `handoffs` map that belongs under `extensions`) once, at the start.

Every pack's entry skill follows the same five references in this skill's folder, read at
`<coreRoot>/skills/feature/references/<file>`; the pack skill adds only its language's commands, navigation,
test idioms and AC tag form:

- [sizing.md](references/sizing.md) — the sizing gate with `bin/size.py`, its thresholds and the route proposal;
- [acceptance-criteria.md](references/acceptance-criteria.md) — EARS criteria, plan `AC:` lines and the
  `bin/trace.py` check;
- [stop-report.md](references/stop-report.md) — `run-state.json` after every workflow return, `--resume`, and the
  report for every `status`;
- [models.md](references/models.md) — who reviews the plan, writes the code and reviews the branch when the
  repository has a `models` block or the user names a model;
- [standard-route.md](references/standard-route.md) — the `standard` route's spec, plan sizing and plan review
  before the workflow call.
