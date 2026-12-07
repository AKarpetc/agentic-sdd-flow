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
3. Load the entry skill and follow it with the same arguments, passing on `roles`, `workflowText` and
   `extensions.extraReviewers` from the resolve output wherever the skill calls a workflow (`args.roles`,
   `args.text`, `args.extensions`). The entry skill's report offers `testing`, `finalReview` and `onDone`,
   and writes text for people through `texts`. The entry skill owns sizing, the route
   and the stop report.
4. Print the resolve `warnings` (for example a top-level `handoffs` map that belongs under `extensions`) once, at the start.
