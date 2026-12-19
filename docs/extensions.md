# Project extensions

A repository plugs its own skills, agents and workflows into the flow through `extensions` in
`.claude/agentic-sdd-flow.json`. The core and the packs stay unchanged. Russian: [extensions.ru.md](extensions.ru.md).

## Extension points

| Point | Value | When it runs |
|---|---|---|
| `roles.<role>` | one name per role (`implementer`, `reviewer`, `tests`, `gapTests`, `verifier`, `debugger`, `planReviewer`, `reconciler`, `security`) | replaces the pack's or the core's agent for that role |
| `extraReviewers` | list of agents | review next to the pack reviewer in every review phase; their findings get an `X<n>-` id prefix, duplicates (same file, line and issue) merge, and all of them go through `findings-verifier` |
| `finalReview` | one skill or workflow | offered in the stop report instead of the pack's final review, when the user asks for a final review |
| `onDone` | list of skills or workflows | offered in the stop report after `done` (open a merge request, deploy a preview, …) |
| `testing` | one skill or workflow | offered in the stop report: check the change on a test environment or a device |
| `texts` | one skill | writes every text people will read: merge request and ticket descriptions, comments, messages |
| `contracts` | list of file paths or `{ "path": ..., "paths": [globs] }` objects | rule files added to every session, subagent and plan prompt next to the overlay contract |
| `handoffs.<key>` | one name per key | takes the task a specialist names in its **Hand-offs** section (`review-environment`, `alerts`, `dashboards`, `service-tests`, …) |

The core lists the configured points in a `<project-extensions>` block at session start, so the entry
skill finds them without reading the config. `extraReviewers` reaches the workflow as
`args.extensions.extraReviewers`.

## References

- `name` — an object in the repository's `.claude/`: `skills/<name>/SKILL.md`, `agents/<name>.md` or
  `workflows/<name>.js`.
- `<plugin>:<name>` — an object of an enabled plugin, such as `asf-swift:ios-e2e`.
- `contracts` takes paths relative to the repository root. An entry `{ "path": ..., "paths": [globs] }` is
  inserted only when a file of the running task matches one glob (`*` within a directory, `**/` across
  directories); with no task files recorded it is always inserted.

## Example

```json
{
  "$schema": "https://raw.githubusercontent.com/AKarpetc/agentic-sdd-flow/main/plugins/agentic-sdd-flow/schemas/agentic-sdd-flow.schema.json",
  "extensions": {
    "extraReviewers": ["team-reviewer"],
    "finalReview": "release-review",
    "onDone": ["open-mr", "deploy-preview"],
    "testing": "env-testing",
    "texts": "team-voice",
    "contracts": [".claude/rules/OVERLAY-CONTRACT.md", { "path": "docs/SQL-RULES.md", "paths": ["**/*.sql"] }],
    "handoffs": { "review-environment": "deploy-preview", "alerts": "alert-rules" }
  }
}
```

## Checking the config

```
python3 <agentic-sdd-flow plugin root>/bin/resolve.py --project-dir <repo> --check
```

Every reference must exist. An error names the key and the closest existing name, and the flow does not
start until the config passes. A top-level `handoffs` map from earlier versions is still read, moved under
`extensions.handoffs`, with a warning.

## Connecting an extension

Ask the agent to "connect `<name>` to testing" (or another point). The `agentic-sdd-flow:connect-extension`
skill finds the object, picks the point, writes the reference, runs the check and shows the changed part
of the config.
