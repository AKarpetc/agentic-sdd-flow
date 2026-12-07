---
name: connect-extension
description: Wire a repository skill, agent, workflow, or rules contract into .claude/agentic-sdd-flow.json under extensions and verify the configuration with resolve.py --check. Use when the user asks to connect, hook up, or register a local or plugin extension in the SDD flow.
license: MIT
metadata:
  version: "0.1.0"
---

# Connect Extension

Connect a project-local or plugin-provided skill, agent, workflow, or rules contract to `agentic-sdd-flow` through `.claude/agentic-sdd-flow.json`.

## Extension Points

Choose the point that matches what the extension does:

| Point | Type | When it runs |
|---|---|---|
| `roles.<role>` | object (`implementer`, `reviewer`, `testsWriter`, `verifier`, `debugger`, `planReviewer`, `reconciler`) | Replaces the default agent for that workflow role |
| `extraReviewers` | list of names | Runs in parallel alongside the pack reviewer |
| `finalReview` | single name | Replaces the final branch review on demand |
| `onDone` | list of names | Offered in the stop report after the flow finishes (`open-mr`, `deploy-preview`, etc.) |
| `testing` | single name | Verification on a test environment or device (`env-testing`, `e2e`) |
| `texts` | single name | Style guide for human-facing text (`team-voice`) |
| `contracts` | list of file paths | Extra rule files layered on top of the core and pack contracts |
| `handoffs.<key>` | single name per key (`review-environment`, `alerts`, `dashboards`, `service-tests`, …) | Takes the task a specialist agent names in its **Hand-offs** section |

The points, reference forms and an example are documented in the plugin repository's `docs/extensions.md`.

## Reference Naming

- Unprefixed `name` resolves inside the repository's `.claude/` directory (`skills/<name>/SKILL.md`, `agents/<name>.md`, or `workflows/<name>.js`).
- Prefixed `<plugin>:<name>` resolves inside an enabled plugin.
- `contracts` takes file paths relative to the repository root (e.g. `.claude/rules/OVERLAY-CONTRACT.md`).

## Steps

1. Locate the target object in `.claude/` or the named plugin. If the user's intent matches more than one extension point, ask them which one to use before editing.
2. Read `.claude/agentic-sdd-flow.json` (create it with `{}` if missing) and add the entry under `extensions`. Preserve all existing keys.
3. Run `resolve.py --check --project-dir <repo-root>` (with `--packs-dir` or active pack tags when available).
4. If `--check` exits 2, fix the reported key or typo and re-run until it exits 0.
5. Report the updated `extensions` block and the check result.
