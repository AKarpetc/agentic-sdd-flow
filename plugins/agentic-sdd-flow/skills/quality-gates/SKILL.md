---
name: quality-gates
description: Use when the sdd workflow's Quality gates phase dispatches you, or when asked how well a branch's tests catch defects in the lines it changed — "run the quality gates", "diff coverage", "mutation testing on the branch", "which changed lines are untested". Runs the language pack's coverageDiff and mutationDiff commands on base..head within a time budget and returns one JSON verdict. For reasoning-only gap analysis use test-gap-analysis.
---

# Quality gates on the changed lines

Two gates over the lines a branch changed: **diff coverage** (every changed line is run by a test) and
**mutations** (no mutant on a changed line survives the tests). The core knows no test tool: the language
pack names them as commands in its `pack.json`, and this skill runs them and reports the result in one shape.
The .NET implementation is `asf-dotnet:dotnet-quality-gates`; read it when a command names it.

## Inputs

| Input | Where it comes from |
|---|---|
| `coverageDiff`, `mutationDiff` | `commands` of the pack's `pack.json`; the workflow receives them as `args.commands` |
| `{packRoot}` | the pack plugin's root (`args.packRoot`) |
| `{repo}` | the repository root |
| `{base}` | a local branch at the base of the range — some tools take only a branch name |
| `{out}` | the report directory, outside the tracked tree |
| budget | `gateMinutes` per gate, 15 by default |

The workflow fills the placeholders before it dispatches you. Run by hand, fill them yourself:

```bash
REPO=$(git rev-parse --show-toplevel); OUT=$REPO/.superpowers/sdd/gates; BASE=asf/gate-base
git -C "$REPO" branch -f $BASE <base-sha>    # delete it with `git branch -D` when you are done
```

## Running a gate

1. A command is either a shell line or a short instruction that names the skill doing the work. Run a
   shell line as written; for an instruction, open the named skill and do the step it names.
2. Narrow to the files you were given when the prompt lists them: the mutation tool's file filter, the
   coverage rows of those files. Report gaps in those files only.
3. Stop a gate that runs past the budget and report it as `not run` with reason `budget`.
4. Write every report under `{out}`, never elsewhere in the repository.

## Verdicts

| Gate | `pass` | `fail` |
|---|---|---|
| `coverage` | every changed line is covered | a changed line no test runs |
| `mutation` | no mutant on a changed line survives | a surviving mutant on a changed line |
| `crap` (when the coverage command scores complexity per method) | every changed method is under the pack's threshold | a changed method at or above it |

`pass` means the gate ran to the end. A gate that did not is `not run`, never `pass`, and `reason` says why:

| Reason | When |
|---|---|
| `no coverage tool` / `no mutation tool` | the tool is not installed or not configured in the project |
| `service unavailable` | the tests need a database, a container or a network service that is not there |
| `budget` | the gate ran past `gateMinutes` |
| `no <command> command` | the pack has no command for the gate |

An equivalent mutant (same observable behaviour) is not a survivor: leave it out and name it in `reason`.

## Output

Return exactly this JSON; paths are relative to the repository root:

```json
{
  "coverage": "pass | fail | not run",
  "mutation": "pass | fail | not run",
  "crap": "pass | fail | not run",
  "reason": "mutation: no mutation tool",
  "survivors": [{ "file": "src/orders/place.ts", "line": 42, "mutator": "equality" }],
  "uncovered": [{ "file": "src/orders/place.ts", "line": 57 }]
}
```

Leave `crap` out when the coverage command reports no complexity score. The workflow sends `survivors` and
`uncovered` to one gap-tests wave, reruns the gates on those files only when the wave committed, and hands what
is still open to the final review as important findings — with the wave's summary when it committed nothing.
