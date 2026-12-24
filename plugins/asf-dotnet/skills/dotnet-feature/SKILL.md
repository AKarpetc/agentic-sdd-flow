---
name: dotnet-feature
description: >
  Single entry point for plan-driven .NET feature work: size the change, then run the route it
  deserves — inline for a one-file fix, a light workflow for a small change, the full
  implement → tests → review → verified fix loop for a feature, the design pipeline for a change
  that crosses services. Use for "implement feature PROJ-123 …", "do task PROJ-123",
  "/dotnet-feature PROJ-123 <description>".
---

# dotnet-feature

Runs one ticket end-to-end. It never pushes, never merges and never opens a PR.

🔴 **Every run starts with the sizing gate in step 2.** Running the full route on a one-file change costs
five to ten times what the change is worth; running the inline route on a cross-service change ships an
unreviewed design. The gate is what makes the flow affordable — do not skip it, and state the tier you
picked in one line before you start work.

## 1. Resolve the inputs

- **Task key**: the first argument matching `taskKeyPattern` from `.claude/agentic-sdd-flow.json`
  (default `[A-Z][A-Z0-9]+-\d+`); else the current branch name of the target repository; else ask.
- **Project**: the argument naming a project, matched against `projects` in the config or a
  directory under the repository root; `projectDir` is its absolute path (the directory holding
  the `.sln`/`.slnx`). Ask if ambiguous.
- **Description**: the rest of the arguments.
- **Forced tier** (optional): `--tier quick|light|mix|standard|deep` anywhere in the arguments, or the user
  saying "just do it" / "full review please". An explicit tier always wins over the gate.
- **`--resume`**: continue the stopped run recorded in `<projectDir>/.superpowers/sdd/run-state.json` —
  skip sizing and go to step 4.
- **Resolve output**: when `/agentic-sdd-flow:feature` handed over, reuse its `bin/resolve.py` output. Called
  directly, run it once, with the core root named in the `<core-contract>` block ("agentic-sdd-flow plugin
  root"):
  `python3 <coreRoot>/bin/resolve.py --project-dir <projectDir> --pack asf-dotnet --pack-tag '<asf-pack … />'`.
  It gives `coreRoot`, `pack.manifest`, `routing` and `workflowArgs` — the pack's roles, wording, gate
  commands, AC tag, test globs and parallelism, ready to spread into every workflow call below.
- **Models by stage**: with a `<models-policy>` block in the context, or when the user names a model for a stage, read
  `<coreRoot>/skills/feature/references/models.md` now: it says who reviews the plan, writes the code and reviews the
  branch on every route below, `quick` included.

## 2. Size the change, then **propose the route** — do not just pick one

🔴 Read `<coreRoot>/skills/feature/references/sizing.md` and run its gate: `bin/size.py` with
`--pack-manifest <pack.manifest>`, then the sizing block with three routes, their costs and your
recommendation. `--tier quick|light|mix|standard|deep` or "just do it" skips the menu. .NET specifics —
the risk paths, the lookup for an ambiguous result and the measured costs to quote — are in
[references/sizing.md](references/sizing.md):

```
Sizing (size.py): 4 production files, one project, no risk path — mix, not ambiguous.
  A. superpowers      brainstorming → TDD in this session, no plugin agent   ≈ $2–4,  4–8 min
  B. mix              A, then the plugin's verified review gate on the branch ≈ $6–10, 12–20 min   ← recommended
  C. agentic (light)  plan → dotnet-sdd, implement/tests per task + review    ≈ $9–14, 20–25 min
Recommended B: one service, but a controller others call changes; the review, the defect floor and the
verifier are what B adds over A. Say A or C to override.
```

The routing policy never suspends a mandatory route (review → `dotnet-code-review`, test authoring →
`tests-writer`, contradiction → `evidence-reconciler`); handing one job to `tests-writer`, `code-reviewer`,
`dotnet-architect` or `debugger` is allowed at any tier.

🔴 **When the brief contradicts the repository, nobody picks a side.** If the budgeted look (or
brainstorming, or the implementer) finds that a criterion in the brief states a behaviour that the code,
a test, a CI assertion, an ADR, a doc, a comment or a consumer note contradicts, dispatch
`agentic-sdd-flow:evidence-reconciler` with the claim, the observed behaviour and the sources you saw
**before** anything changes that behaviour. It weighs every source (executed > decided > descriptive >
intent) and returns `brief`, `code` or `undecided` with the evidence. `brief` → the code drifted: fix it
at the root and correct the stale comment/doc. `code` or `undecided` → the brief is wrong or the record is
split: show the evidence table to the user and **stop until they rule** — never "fix" an ADR, a CI
assertion or a consumer contract to match a ticket. Inside `dotnet-sdd` this happens on its own
(Reconcile phase; the workflow returns `status: 'contradiction'` for you to act on).

## Acceptance criteria, plan tasks and tests

Every design or spec ends with numbered EARS criteria and every plan task with an `AC:` line, as
`<coreRoot>/skills/feature/references/acceptance-criteria.md` sets out. A .NET test written for a criterion
carries its id as `[Trait("AC", "AC-1")]` on the test method.

## Route map

| Route | Section | What runs |
|---|---|---|
| A `superpowers` (= `quick`) | 3q | the superpowers flow in this session, no plugin agent |
| B `mix` | 3m | 3q, then `dotnet-sdd` in `mode: 'review'` on the branch |
| C `agentic` — `light` | 3l | short plan → `dotnet-sdd` `mode: 'light'` |
| C `agentic` — `standard` | 3s | spec (brainstorm only when the brief is open) → plan → one plan review → `dotnet-sdd` |
| C `agentic` — `deep` | 3d | `architecture-design` first, then `standard` |

## 3q. `quick` — the superpowers flow, no plugin agents

A one- or two-file change does not need the plugin's machinery; it needs the plugin's *rules*, and those
are already in force through the hooks (the injected contract, the write gate on `.cs`/`.csproj`). So:

1. Record the branch point: `git -C <projectDir> rev-parse HEAD` → `base`.
2. Invoke `superpowers:brainstorming` and let it size the change itself; its design carries the
   `## Acceptance criteria` list. When it concludes spike or bounded (it will, for a `quick` change),
   continue with `superpowers:test-driven-development` in this session — red test, code, green, refactor —
   for every criterion, including the entry point (endpoint, handler) once, each test tagged with its id.
3. Dispatch **no** plugin agent: no implementer, no `tests-writer`, no reviewer, no workflow — unless models by
   stage are in force (step 1): then `code` and `finalReview` go to the agents `models.md` names, and the review
   comes before the report. The write gate rejects a convention violation the moment it is written; the tests
   are yours to write, under the test contract in your context.
4. Stage the change and trace it before the commit (acceptance-criteria.md, *Trace before the commit*):
   `python3 <coreRoot>/bin/trace.py --spec <design file> --diff <base> …`; each `AC-n has no test` gets its test first.
5. Commit as `<TASK-KEY>: <Description>` on the current branch, report the branch and "not pushed", and stop.

Measured on the benchmark's simple task (T5, Opus 5): this flow delivers 5/5 with an endpoint test in
≈ 4 minutes for ≈ $2; the same change through `light` cost $7 and 16 minutes for the same tree. If a
fourth production file opens, or brainstorming itself concludes the change is not bounded, escalate to
`light` and say so.

## 3m. `mix` — superpowers writes it, the plugin gates it

The fastest writer and the gate the writer does not have. Nothing else.

1. Record the branch point first: `git -C <projectDir> rev-parse HEAD` → `base`.
2. Do the work exactly as in **3q** (brainstorming → `superpowers:test-driven-development` → trace),
   committing as you go. No implementer, no `tests-writer`, no plan.
3. Gate it, with the design file as `spec` so the final review traces the criteria:
   `Workflow({ name: 'asf-dotnet:dotnet-sdd', args: { ...workflowArgs, project, projectDir, taskKey, mode: 'review', base, spec } })`.
   Review mode has no plan and no tasks: it reviews the whole branch once at full effort, sends every
   critical/important finding and every `defect` through `findings-verifier`, runs one fix wave and a
   scoped re-review, and returns the same result shape as any other run.
4. Continue at step 4 (run state and resume).

Use it when the change lives in one service but somebody else's code depends on its behaviour — the
review, the defect floor and the verifier are what you are paying for, and they cost one agent pass over
a finished branch instead of three per plan task.

## 3l. `light` — plan, then the light workflow

1. Skip `superpowers:brainstorming`. Write the plan yourself as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md`
   with `### Task N` headings, a Files block, an `AC:` line when the brief states criteria, and a test line
   per task — the same shape `writing-plans` produces, only shorter (usually two or three tasks). Do **not**
   dispatch `plan-reviewer`.
2. `Workflow({ name: 'asf-dotnet:dotnet-sdd', args: { ...workflowArgs, project, projectDir, plan, taskKey, mode: 'light' } })`.
   Light mode implements and tests each task, then reviews the **whole branch once** at the end with one
   fix wave — there is no per-task review loop and no plan review.
3. Continue at step 4 (run state and resume).

## 3s. `standard` — spec, plan, one plan review, full workflow

🔴 Read `<coreRoot>/skills/feature/references/standard-route.md` and follow it for steps 1–3.

1. **Design** — when the ticket already states the behaviour completely (endpoints, statuses, rules), skip
   the brainstorming questions and write the spec with its `## Acceptance criteria` yourself. Otherwise invoke
   `superpowers:brainstorming` with the description and keep its approval gate; the design pipeline is for
   `deep`. If brainstorming concludes **spike** or **bounded**, drop to `quick` and finish in this session.
2. **Plan** — invoke `superpowers:writing-plans`, with an `AC:` line on every task and tasks sized as the
   reference sets out. Save the plan as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md` (`plansDir` from config,
   default `temp/plans/`, resolved from the repository root — never inside the target project's tracked tree).
   When the skill offers its **Execution Handoff** menu, do not show it.
3. **Plan review — one round, a second only for critical or important findings.** Dispatch
   `agentic-sdd-flow:plan-reviewer` with the plan path, the spec path and `coreRoot`, and tell it to run
   `python3 <coreRoot>/bin/trace.py --spec <spec> --plan <plan>`: on exit code 1 each printed line is an important
   finding of area `traceability`. A second round goes to a fresh `plan-reviewer` with the prior verdict in its
   prompt, never through `SendMessage` to the first one. When the plan is approved, pass `skipPlanReview: true`
   to the workflow.
4. `Workflow({ name: 'asf-dotnet:dotnet-sdd', args: { ...workflowArgs, project, projectDir, plan, taskKey, spec, skipPlanReview: true } })`.
   (This skill's instructions are the user's opt-in for the Workflow tool.) If the runtime reports the name
   as unknown, the plugin was installed during this session — ask the user to restart Claude Code, then retry.
   On a plan of six tasks or more, independent tasks run in parallel waves of up to `min(maxParallel, packMaxParallel)`; the quality gates
   run after the last task within `gateMinutes`. Continue at step 4 (run state and resume).

## 3d. `deep` — the design pipeline first

1. Run `superpowers:brainstorming` through its clarifying questions (its step 3), then:
2. Resolve `plansDir`, `adrDir` from `.claude/agentic-sdd-flow.json` (defaults `temp/plans`,
   `docs/architecture/decisions`), `specsDir = docs/superpowers/specs` under the repository root,
   `slug = <TASK-KEY>-<kebab topic>`, `workDir = <plansDir>/architecture/<slug>`, and the projects
   list `[{ name, dir, solution }]` (from `projects` in the config or the resolved project directories).
3. **Size the pipeline too.** Pass `scope: 'compact'` unless the change spans two or more services *and*
   either crosses a trust boundary or touches a store; with `compact`, also pass
   `trustBoundaryChange: true|false` and `dataChange: true|false` honestly — they gate the threat model and
   the data review. `compact` runs one judge focus instead of five and keeps the three lenses.
4. First run (read-only):
   `Workflow({ name: 'agentic-sdd-flow:architecture-design', args: { brief, projects, nfrs, workDir, adrDir, specsDir, slug, scope, trustBoundaryChange, dataChange, roles: { security: 'asf-dotnet:security-auditor' }, text } })`,
   where `text` is `workflowArgs.text`, the pack's `workflowText`.
   If the name is unknown, run it via `scriptPath: '<agentic-sdd-flow plugin root>/workflows/architecture-design.js'`.
5. Present to the user, verbatim from the result: the winner and runner-up (`decision.winnerId`,
   `decision.runnerUpId`, their summaries and estimates), the decision table, `decision.openDecisions`,
   `threats` with `critical`/`important` severity, `data.findings`, and `unanswered` drivers, and the
   paths of the proposal files whose mermaid sketches show each design. Ask
   which proposal to approve (or what to change). **Stop until the user answers.**
6. Second run — a **record** pass, not a replay: the same call plus `approvedProposalId`, `resumeFromRunId`
   from the first run, and 🔴 **`priorRun`: the whole result object the first run returned**. With `priorRun`
   the workflow skips phases 1–7 and goes straight to the ADRs and the spec. Without it the panel runs again,
   and the resume cache only saves you while every prompt is byte-identical — so the moment you improve the
   brief in answer to the design review, the cache misses and the whole pipeline replays (measured
   2026-09-08: 21 minutes, aborted by hand). **Never edit the brief between the two calls** — corrections to
   the design go into the record pass as part of `priorRun.designReview`, or into the spec fix pass.
   Then continue with brainstorming's steps 7–8 (spec self-review, user reviews the spec) on `specPath`.
   If the second run's `decision.winnerId` differs from the id you approved, stop and show both — do not
   write ADRs from a different decision table.
7. Continue at step 3s with that spec (plan → one plan review → the workflow).

`workflowArgs` comes from `bin/resolve.py` (step 1): `coreRoot`, `packRoot`, `roles` (with `gapTests`),
`text`, `commands`, `acTag`, `testGlobs`, `risk`, `packMaxParallel`, and from the repository config `maxParallel`
and `gateMinutes` when set, and `extensions` = `{ extraReviewers }` when the repository has them — those
reviewers then review next to the pack reviewer, and their findings go through the same verifier.

## 4. Run state and resume

🔴 **After every workflow return, whatever the `status`, write `<projectDir>/.superpowers/sdd/run-state.json`**
before the report, with `call.name` = `asf-dotnet:dotnet-sdd`. `--resume`, and every answer to a stopping
report, starts a fresh run from it with `args.resume`, `skipPlanReview: true` and the answer as `args.answers`
or `args.truth`. The file, the args and the fallback to `resumeFromRunId` are in
`<coreRoot>/skills/feature/references/stop-report.md`.

The active-pack mark names the run's packs for the hooks; the `quick` route does not mark. `<runId>` is
`<TASK-KEY>-<UTC yyyymmddHHMM>`, taken once and kept as `runId` in `run-state.json` so `--resume` reuses it.

- Mark right before every `asf-dotnet:dotnet-sdd` call: the step 1 resolve command plus `--mark-active <runId>` and
  one `--mark-file <path>` per plan task file (on `mix`, per file of `git diff --name-only <base>`). Exit 3
  means another run holds the project.
- On exit 3 show the stderr message and stop; the user may release a stale run with the `--clear-active`
  command it names. Never run that command on your own.
- Refresh it with the same command after every workflow return.
- Clear it on `done`, `partial` or an error:
  `python3 <coreRoot>/bin/resolve.py --project-dir <projectDir> --clear-active <runId>`.

## 5. Stop report

🔴 Read `<coreRoot>/skills/feature/references/stop-report.md` before the first report of a run and render
every report from it: one per return, only in this session; `done` runs
`superpowers:finishing-a-development-branch` and ends with the branch and "not pushed"; each stopping status
lists its decisions with their exact answer forms. With a `<project-extensions>` block: `texts`, `testing`,
`finalReview`, `onDone` and `handoffs` as that file sets out.
