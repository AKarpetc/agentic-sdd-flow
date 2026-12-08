# Stop report and resume

Every workflow return ends in one report, delivered only in this session — no Slack, mail, chat or other
channel, also when the run finished in the background. Write `.superpowers/sdd/run-state.json` first, then
the report.

## Run state

After **every** workflow return, whatever the `status`, write `<projectDir>/.superpowers/sdd/run-state.json`:

```json
{
  "status": "<result.status>", "route": "<result.route>", "tasks": "<result.tasks>",
  "head": "<result.head>", "range": "<result.range>", "base": "<range.split('..')[0]; the previous file's base when range is empty>",
  "openFindings": "<result.openFindings>",
  "openQuestions": "<result.openQuestions>", "waves": "<result.waves>", "gates": "<result.gates>",
  "call": { "name": "asf-dotnet:dotnet-sdd", "args": "<the args of this call without resume, answers and truth>" }
}
```

Values are the result's, unchanged, except `base`: a run that stops before it knows its range returns an empty
`range`, and `base` keeps the one recorded before. `call` lets `--resume` rebuild the run in a later session.

## Resume

An answer to a stopping report, or `/dotnet-feature <TASK-KEY> --resume`, starts a **fresh** run from the
state file, not a `resumeFromRunId` replay — so a plan edited after the stop is executed as edited, and
approved tasks are not run again:

```
args = { ...state.call.args,
         resume: { approved: state.tasks.filter(t => t.status === 'approved').map(({ id, commits }) => ({ id, commits })),
                   head: state.head, base: state.base,
                   patches: Object.fromEntries(state.tasks.filter(t => t.patch && t.status !== 'approved').map(t => [t.id, t.patch])) },
         skipPlanReview: true, answers, truth }
```

`patches` hands a stopped task the work it left (`tasks[].patch`): the task applies it first and finishes from there.

`args.answers` and `args.truth` come from the user's answer (below); leave out what is empty. Keep
`skipPlanReview: true` unless the answer is `fix plan`. The workflow checks each approved task's commits
against the branch (by commit, then by `git patch-id`, so a rebase survives) and skips them. With no state
file (the session died before the workflow returned) fall back to `resumeFromRunId`.

## Header — every status

```
<status> · route <the tier you ran> (workflow <route>) · branch <branch> · <range>
Tasks:    T1 approved (c1a2b3c) · T2 blocked · T3 skipped
Gates:    coverage pass · mutation pass          ← "not run: <reason>" when a gate did not run
Deferred: M1 src/Orders/T1.cs:3 rename `res` to `result`      ← "none" when empty
```

`status`, `route` and `range` are the result's; `branch` is `git -C <projectDir> branch --show-current`;
`tasks` lists every task with its status and short commits; `gates` shows each gate as `pass`, `fail` or
`not run` with `reason`, never a gate that did not run as passed; `deferred` lists the minor findings left
for later, one line each.

## Per status

Answer forms are exact: one line per decision, mapped to the resume args.

### `done`

Invoke `superpowers:finishing-a-development-branch` and decline merge, push and PR. After the header, offer
the project extensions' `testing`, `finalReview` and `onDone` one line each, then end the report with:

```
Branch <branch> — not pushed.
```

### `blocked`

List each entry of `openQuestions` as a decision, with the task's ruling from `rulings` (its stage and status:
`needs_context`, `blocked`, `no_report` …):

```
Decision 1 — T2: Should a cancelled order release its reserved stock?
  Answer: T2: <answer>
```

| Answer | Resume with |
|---|---|
| `T<id>: <answer>` | `args.answers = { "<id>": { "<question>": "<answer>" } }`; the task reruns with the answer in its prompt |

Two rulings stop before any task and take their own answers:

| Ruling | Show | Answer | Resume with |
|---|---|---|---|
| `no_ac_ids` | the spec path: its criteria have no `AC-` ids | `number them` | you number the criteria `AC-1…` in EARS form in the spec, put an `AC:` line on each plan task, show the diff, resume |
| | | `no AC` | `requireAc: false` |
| `missing_commits` | the task (`approved`, `missing: true`) and the commits the branch no longer has | `restored` | the user put them back: resume unchanged — the task stays in `resume.approved` and its commits are checked again |
| | | `redo T<id>` | resume without that task in `resume.approved`, so it runs again |

### `contradiction`

For each entry of `reconciled` whose `verdict` is not `brief`, or whose `confidence` is `low`, show the
`claim` (what the brief says), the `observed` behaviour with its file and line, the `verdict` with its
`confidence`, the `evidence` table (source · tier · supports), the `staleSources` and the reconciler's
`questions`. The matching `openQuestions` entry names the task. Then list every other entry of `openQuestions` as
under `blocked` — a wave can stop on a contradiction in one task and a question in another — with its answer form.

```
Decision 1 — T2: the brief and the repository disagree
  Brief:    A shipped order cannot be cancelled.
  Observed: CancelOrderHandler.cs:52 cancels a shipped order within 24 hours
  Verdict:  code (high)
  Evidence: tests/Orders.Tests/CancelOrderTests.cs:41 · executed · code
            docs/adr/0007-cancellation.md · decided · code
  Answer:   T2: brief | T2: code
```

| Answer | Resume with |
|---|---|
| `T<id>: brief` | `args.truth = { "<id>": "brief" }`: the code drifted, the task changes it and corrects the stale records |
| `T<id>: code` | `args.truth = { "<id>": "code" }`: the brief is wrong; say so in the final report, the ticket's author corrects it, the repository stays as it is |

### `unstable`

List the tasks whose ruling is `unstable` with what the fix loop could not close: `openFindings` (id,
`file:line`, severity, issue) and whether they were `parked` (the fix cap was reached) or `stalled` (rounds
without progress). Findings of the final review carry task `0` and are answered as `final`.

```
Decision 1 — T2: 1 finding still open after the fix cap
  F1 important defect src/Orders/T2.cs:14 — a cancelled order can be cancelled again
  Answer: T2: fix | T2: park | stop
```

| Answer | Then |
|---|---|
| `T<id>: fix` (`final: fix`) | fix the listed findings in this session test-first, commit, and resume with the task approved, its commits plus yours; the final review checks them again |
| `T<id>: park` | resume with the task approved; its findings go to the report as known open findings |
| `final: park` | no resume: every task is approved and the final review ran, so the report lists the findings as known open findings and ends with the branch and "not pushed" |
| `stop` | no resume: the report ends with the branch and "not pushed" |

When the route was `light` and a parked finding is `critical` or `important`, offer a `standard` rerun in one
line instead of another light wave.

### `plan_rejected`

Show `planVerdict.summary` and each entry of `openQuestions` — the reviewer's findings, `[id] area: issue`,
with their task.

```
Decision 1 — plan: [P1] traceability: AC-4 is not referenced by any task
  Answer: fix plan | run as is
```

| Answer | Resume with |
|---|---|
| `fix plan` | apply every finding to the plan yourself, then resume without `skipPlanReview`: the workflow reviews the edited plan once |
| `run as is` | `skipPlanReview: true` |
