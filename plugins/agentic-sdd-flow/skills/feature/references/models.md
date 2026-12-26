# Models by stage

Read this when the context has a `<models-policy>` block, or when the user names a model or a tool for a stage. It says
who works, on every route, `quick` included; the routes themselves stay as they are.

`M` below is `python3 <coreRoot>/bin/models.py --project-dir <projectDir>`.

## Who wins

1. What the user asked for in this conversation, for this ticket only.
2. The `models` block of `.claude/agentic-sdd-flow.json`.
3. Without either, the stage goes as it always has.

| The user says | Do |
|---|---|
| "this time Antigravity writes the code", "review the plan with Opus only" | `M resolve <stage> --use <models>` and work with its answer. The config stays as it is |
| "always …", "from now on …", "change the config" | `M set <stage> --operator and\|or --models <a,b>` (`--escalate-after`, `--risky`, `--reviewers`, `--size <name>` for one size; `M unset <stage>`), then show `M show` |
| "everything on Opus" | `--use claude:opus` for every stage of this ticket |

A model is `claude:<opus|sonnet|haiku|fable>` or `agy:<name>`; `agy models` lists the names. When the user's word fits
several ("Neon"), take the `-high` one and say which.

## Before a stage

A stage with `bySize` differs by the size of the change. Give `resolve` what to measure: `--base <sha>` (and `--head`) for
finished work, `--plan <plan>` before it, always with `--pack <packRoot>`, which knows tests and risk paths. `size` in the
answer names what fitted, `measured` says what was counted; name both in the report. For `review` and `finalReview` measure only
finished, committed work: a plan says nothing of how far it grew, and the pack's workflow measures these two itself, so
leave them in `workflowArgs.stages` as `bin/resolve.py` gave them. The other stages it takes as you resolved them. Never judge the size by eye. `source`
`none` with a `size` means: go as without the block. The user's word for this ticket wins here too.

`M resolve <stage>` answers with `run`, `fallback`, `skipped`, `reviewers`, `escalateAfter`, `risky`:

- `and` → everybody in `run` works. `or` → the one in `run`; when it gives no answer, the next of `fallback`.
- `skipped` → name it in the report with the reason: "Neon did not take part: quota until 25.12 15:14". Never let a review
  that ran with half of its models look complete.
- `blocked` true (exit 5) → nobody can work: stop and ask the user which model takes the stage.
- A Claude agent that stops on a usage limit → `M mark claude:<model> --why "usage limit" [--until <ISO time>]`, then
  resolve again.

For the pack's workflow put the answers into `workflowArgs.stages.<stage>`; `bin/resolve.py` has filled them from the
config already, so only a request for this time needs it.

## The stages

- **context** — agents that only look things up run on this model.
- **plan** — made in this session. When this session runs on another model, say so once, with `/model`, and go on.
- **planReview** — on `standard` and `deep`, in place of their one plan review; `quick`, `mix` and `light` have none. Every model of `run`: a Claude one as the `planReviewer` role with
  that `model`; an `agy` one as below with `--plan <plan> --context <spec>`. Put the findings that hold into the plan.
- **code** — a change of one file you write here: handing it over costs more. Otherwise the `implementer` role with the
  stage's `model` writes, one plan task at a time, each in a fresh agent; without a plan the design file is its brief and
  the whole change is one task. Give it the task, the files, the acceptance criteria and the test-first rule, and check
  its diff and its test run before the next one.
  - A task that touches a risk path of the pack starts on `risky`.
  - Count failures of a task: red tests after its work, a review that found something real. After `escalateAfter` of them
    a fresh agent on the next model takes the task, with what was tried. A model that is out is no failure.
  - `agy:<model>` writes only as a worker in a worktree of its own: write the brief as the `orchestrate` skill says and
    launch one worker, `asf-hub dispatch --tool antigravity --model <model> …` (`orchestration` must be in the config).
    Then wait, answer and review as that skill says. Its commits are on the branch of its worktree, not where you are:
    every later step of the route takes that worktree as `projectDir` and the commit it started from as `base`.
- **review** — after a task, where the route reviews tasks. The workflow does it.
- **finalReview** — once, the very last: the branch is finished, tests are green, other findings are fixed. `mix` and the
  agentic routes run it in the workflow. On `quick` it comes between the commit and the report, unless the change is one file
  (a stage with `bySize` decides that by its sizes instead):
  every model of `run` as the `reviewer` role with that `model` or as below, and every agent in `reviewers`, by the steps
  the repository describes for it. Merge equal findings, send the serious ones through `findings-verifier`, fix what is
  real in one wave and let one Claude reviewer check the fix.

## A review by an Antigravity model

```
M review --detach --model agy:<name> --base <sha> [--head <sha>] --context <spec> --context <rules> --out <file>
M wait <file>          # exit 4: not ready, run it again
```

It reads a detached worktree in plan mode and a sandbox and changes nothing. `status` is `ok` with `findings`, `skipped`
(quota, not installed, not signed in) or `failed`; with `unparsed` read its `text`. Its findings are claims like any
others: check them in the code before you act on them.
