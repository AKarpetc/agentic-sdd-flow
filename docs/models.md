# Models by stage

Strong models plan and review, a cheap one writes, and when the quota of one subscription is gone another one works. The
`models` block of a project's `.claude/agentic-sdd-flow.json` says who does what. Without it everything goes as before.
Russian: [models.ru.md](models.ru.md).

```json
"models": {
  "context":     { "models": ["claude:sonnet"] },
  "plan":        { "models": ["claude:opus"] },
  "planReview":  { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"] },
  "code":        { "operator": "or", "models": ["claude:sonnet", "claude:opus"], "escalateAfter": 2, "risky": "claude:opus" },
  "review":      { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"] },
  "finalReview": { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"], "reviewers": ["team-reviewer"] }
}
```

| Field | Meaning |
|---|---|
| `operator` | `and`: everybody who is available works. `or`, the default: the first who is; the order is the priority |
| `models` | `claude:opus`, `sonnet`, `haiku` or `fable`; `agy:<name>` from `agy models` |
| `escalateAfter` | `code`: after so many failures of a task the next model takes it. Red tests and a real finding of a review count, a model that is out does not |
| `risky` | `code`: the model for tasks on the pack's risk paths, such as migrations |
| `reviewers` | `review`, `finalReview`: agents of the project that review next to the models, each on its own model |
| `bySize` | who works instead on a change of a size, see [By the size of the change](#by-the-size-of-the-change) |

| Stage | When | `claude:` | `agy:` |
|---|---|---|---|
| `context` | agents that only look things up | an agent on this model | read by no route yet |
| `plan` | brainstorming and the plan | the session itself; on another model it says so | no |
| `planReview` | on the `standard` and `deep` routes | an agent in a fresh context | read-only |
| `code` | a change of more than one file | an agent, one plan task at a time | a worker in its own worktree, see [orchestrate.md](orchestrate.md) |
| `review` | after a task on the routes that review tasks | an agent | read-only |
| `finalReview` | once, when the branch is finished; without an entry it goes like `review` | an agent | read-only |

## By the size of the change

`sizes` names sizes of your own; `bySize` of any stage says who works on a change of that size:

```json
"models": {
  "sizes": {
    "tiny":  { "maxFiles": 1, "maxLines": 40 },
    "small": { "maxFiles": 8, "maxLines": 200, "maxProjects": 1 }
  },
  "finalReview": {
    "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"], "reviewers": ["team-reviewer"],
    "bySize": {
      "tiny":  "default",
      "small": { "operator": "or", "models": ["agy:gemini-4-neon-high", "claude:opus"] }
    }
  }
}
```

Here a change of a file goes as it does without the block, a small one gets one reviewer — Neon, or Opus when Neon is out —
and everything else gets both and the team's reviewer.

| Field of a size | Meaning |
|---|---|
| `maxFiles`, `maxLines`, `maxProjects` | the most production files, added and removed lines, and projects that still fit |
| `risk` | risk paths of the language pack: `false`, the default, allows none; `true` allows any; a list allows those of `contract`, `migration`, `store`, `publicEntry`, `internalEntry`, `infra` |

- The first size that fits is taken, so write the smallest first. A change that fits none takes the entry of the stage itself.
- An entry of a size stands alone: nothing is taken over from the stage, `reviewers` included. `"default"` means as without
  the `models` block.
- Without `sizes` there is one, `small`, as above.
- `finalReview` measures the committed diff of the whole repository since the branch left its base, so a change that grew is no
  longer small; `review` measures the commits of its task. `planReview` and `code` measure the plan, by its files: a size with `maxLines` never fits a plan, so
  give these stages one without it.
- Tests, Markdown and lock files do not count, nor does an edit of an existing entry point count as a risk. What cannot be
  measured, as the lines of a binary file or a submodule, never makes a change smaller.

```
python3 <core>/bin/models.py size --base main --pack <pack>      # which size, and what was counted
python3 <core>/bin/models.py set finalReview --size small --models agy:gemini-4-neon-high,claude:opus
python3 <core>/bin/models.py set finalReview --size tiny --models default
python3 <core>/bin/models.py unset finalReview --size small
```

## For one ticket, or for good

What you say in the conversation wins over the config, for that ticket: "Antigravity writes the code this time", "review
the plan with Opus only", "everything on Opus". "Always …" changes the config; so does the command:

```
python3 <core>/bin/models.py show
python3 <core>/bin/models.py set code --models claude:sonnet,claude:opus --escalate-after 2 --risky claude:opus
python3 <core>/bin/models.py unset review
```

## When a model is out

A model is out when its quota is gone, its program is not installed or nobody is signed in. Antigravity says when the
quota comes back; until then the model is not asked again (`~/.agentic-sdd-flow/state/models.json`). The report names
everybody who did not take part and why. When nobody of a stage is left, the work stops and asks you.

Antigravity reviews in plan mode and a sandbox, in a detached worktree of its own. Its findings go through the same
check as those of any other reviewer. A Gemini model refuses a request when an MCP server of `agy` describes a tool with
a schema it does not take; the review is then asked again, up to four times. When that does not help, `agy mcp list` shows
the servers and `agy mcp disable` turns one off.
