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
  skip sizing and go to [Resume](references/stop-report.md#resume).
- **Resolve output**: when `/agentic-sdd-flow:feature` handed over, reuse its `bin/resolve.py` output. Called
  directly, run it once, with the core root named in the `<core-contract>` block ("agentic-sdd-flow plugin
  root"):
  `python3 <coreRoot>/bin/resolve.py --project-dir <projectDir> --pack asf-dotnet --pack-tag '<asf-pack … />'`.
  It gives `coreRoot`, `pack.manifest`, `routing` and `workflowArgs` — the pack's roles, wording, gate
  commands, AC tag, test globs and parallelism, ready to spread into every workflow call below.

## 2. Size the change, then **propose the route** — do not just pick one

🔴 **The gate spends at most two tool calls, then the sizing block.** The first is the sizing script:

```
python3 <coreRoot>/bin/size.py --pack-manifest <pack.manifest> --project-dir <projectDir> \
  --brief '<description>' [--plan <plan.md>] [--cap <routing.maxAutoTier>]
```

It counts production files, projects and the pack's risk globs ([references/sizing.md](references/sizing.md))
and prints `{ signals, route, ambiguous, candidates?, capped_from?, reasons }`. `route` is the recommendation:
`quick` → A, `mix` → B, `standard` or `deep` → C.

- `ambiguous` false → take `route`; no judgement of yours.
- `ambiguous` true → choose between the two `candidates` only, by the Specification question in sizing.md;
  the second tool call may be one lookup that settles it (one Grep for the symbol the brief names, or
  `roslyn-query.py <project> get_endpoint_map`).
- `capped_from` → the signals asked for more than `routing.maxAutoTier`: recommend that route in one line,
  say what it would buy, and continue at `route` until the user answers.
- Quote `reasons` in the Sizing line.

Reading the services is the work of the route you pick, not of the gate — the gate must be cheaper than the
work. Then **present three routes with what each costs, recommend one, and say why** — in this shape, at most
ten lines, before any work starts:

```
Sizing (size.py): 4 production files, one project, no risk path — mix, not ambiguous.
  A. superpowers      brainstorming → TDD in this session, no plugin agent   ≈ $2–4,  4–8 min
  B. mix              A, then the plugin's verified review gate on the branch ≈ $6–10, 12–20 min   ← recommended
  C. agentic (light)  plan → dotnet-sdd, implement/tests per task + review    ≈ $9–14, 20–25 min
Recommended B: one service, but a controller others call changes; the review, the defect floor and the
verifier are what B adds over A. Say A or C to override.
```

Rules for the proposal:

- 🔴 **A repository's routing policy outranks the script.** `routing` in `.claude/agentic-sdd-flow.json`
  (`default`, `maxAutoTier`) is injected into your context as a `<routing-policy>` block and comes back in the
  resolve output. Where it is set, `default` is what you take unless the signals demand more, and you
  **never** route above `maxAutoTier` on your own judgement. The policy never suspends a mandatory route
  (review → `dotnet-code-review`, test authoring → `tests-writer`, contradiction → `evidence-reconciler`)
  and never suspends the rules. **It does not forbid agents, only routes**: handing one job to the agent that
  owns it — `tests-writer`, `code-reviewer`, `dotnet-architect` or the `architecture-design` workflow for a
  design question, `debugger` for a root cause — is allowed at any tier when the work needs it; what the
  ceiling stops is buying a plan-driven workflow's whole agent chain for the ticket unasked.
- **The user's answer wins**, including "just do it" (→ A) and `--tier quick|light|mix|standard|deep` (→ that route).
  `light` comes only this way: the script never returns it.
- **Non-interactive or headless run** (no human to answer, a benchmark, a `-p` session): take the
  recommendation, state it in one line, continue. Never block on the menu.
- **Estimates come from [sizing.md](references/sizing.md)**, which carries the measured numbers. Do not invent
  a figure; if a route has no measurement for this size, say `unmeasured`.
- **One route up, never two**, and only on evidence found during the run:
  - A → B when the change turns out to touch a third production file or a behaviour another service reads;
  - B → C when a task needs a migration, a contract change, or the review finds a `critical`;
  - C → `deep` **only with the user's word**.
  Rerunning `size.py --plan` on a plan you wrote is such evidence.
- De-escalation mid-run is not allowed: once the design pipeline has run, its spec is executed.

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

Every route that writes a design or a spec (brainstorming in 3q, 3m and 3s, the spec of 3d) ends it with an
**`## Acceptance criteria`** section: one list item per criterion, numbered, in EARS form —

```
## Acceptance criteria
- AC-1: When <trigger>, the <system> shall <response>.
- AC-2: While <state>, the <system> shall <response>.
- AC-3: If <unwanted condition>, then the <system> shall <response>.
- AC-4: The <system> shall <response>.                  (always)
- AC-5: Where <feature is enabled>, the <system> shall <response>.
```

- Every plan task carries an `AC:` line naming the criteria it implements (`AC: AC-1, AC-3`); every id of the
  spec appears on at least one task. The plan reviewer runs `trace.py --plan` and blocks on a missing one.
- Every test written for a criterion carries its id the pack's way — in .NET `[Trait("AC", "AC-1")]` on the
  test method (`workflowArgs.acTag` is the pattern the scripts match).
- Pass the spec to the workflow as `spec`: Analyze stops the run before Implement when it has no `AC-` ids,
  and the final review reports each criterion without a tagged test as an important finding.

## Route map

| Route | Section | What runs |
|---|---|---|
| A `superpowers` (= `quick`) | 3q | the superpowers flow in this session, no plugin agent |
| B `mix` | 3m | 3q, then `dotnet-sdd` in `mode: 'review'` on the branch |
| C `agentic` — `light` | 3l | short plan → `dotnet-sdd` `mode: 'light'` |
| C `agentic` — `standard` | 3s | brainstorm → plan → one plan review → `dotnet-sdd` |
| C `agentic` — `deep` | 3d | `architecture-design` first, then `standard` |

## 3q. `quick` — the superpowers flow, no plugin agents

A one- or two-file change does not need the plugin's machinery; it needs the plugin's *rules*, and those
are already in force through the hooks (the injected contract, the write gate on `.cs`/`.csproj`). So:

1. Record the branch point: `git -C <projectDir> rev-parse HEAD` → `base`.
2. Invoke `superpowers:brainstorming` and let it size the change itself; its design carries the
   `## Acceptance criteria` list. When it concludes spike or bounded (it will, for a `quick` change),
   continue with `superpowers:test-driven-development` in this session — red test, code, green, refactor —
   for every criterion, including the entry point (endpoint, handler) once, each test tagged with its id.
3. Dispatch **no** plugin agent: no implementer, no `tests-writer`, no reviewer, no workflow. The write gate
   rejects a convention violation the moment it is written; the tests are yours to write, under the test
   contract in your context.
4. Stage the change and trace it before the commit:
   `python3 <coreRoot>/bin/trace.py --spec <design file> --diff <base> --project-dir <projectDir> --pattern '<workflowArgs.acTag>' --tests <workflowArgs.testGlobs…>`.
   Each printed `AC-n has no test` gets its test first; exit 0 means every criterion has one.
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

## 3s. `standard` — brainstorm, plan, full workflow

1. **Design** — invoke `superpowers:brainstorming` with the description and keep its approval gate. Its own
   steps 4–5 (propose 2–3 approaches, present the design) carry the design and its `## Acceptance criteria`;
   the design pipeline is for `deep`. If brainstorming itself concludes **spike** or **bounded**, drop to
   `quick` and finish in this session.
2. **Plan** — invoke `superpowers:writing-plans`, with an `AC:` line on every task. Save the plan as
   `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md` (`plansDir` from config, default `temp/plans/`, resolved from the
   repository root — never inside the target project's tracked tree). When the skill offers its
   **Execution Handoff** menu, do not show it.
3. **Plan review — at most twice, and the second one is the last.** Dispatch
   `agentic-sdd-flow:plan-reviewer` with the plan path, the spec path and `coreRoot`, and tell it to run
   `python3 <coreRoot>/bin/trace.py --spec <spec> --plan <plan>`: on exit code 1 each printed line is an important
   finding of area `traceability`. Apply every critical and important
   finding to the plan yourself and dispatch the reviewer once more (it verdicts the prior ids first).
   🔴 **Do not dispatch a third time.** If the second pass still returns findings, apply them and execute —
   only an unresolved `critical` (a task that cannot be implemented as written) buys one more round, and
   then you say so in one line. A third round bought nothing measurable and cost 20 minutes of reviewer time
   on the 2026-09-08 deep run, on a plan whose implementation was then cut short by the budget.
   When it approves, pass `skipPlanReview: true` to the workflow — the workflow's own Plan review phase
   would otherwise review the same plan a second time.
4. `Workflow({ name: 'asf-dotnet:dotnet-sdd', args: { ...workflowArgs, project, projectDir, plan, taskKey, spec, skipPlanReview: true } })`.
   (This skill's instructions are the user's opt-in for the Workflow tool.) If the runtime reports the name
   as unknown, the plugin was installed during this session — ask the user to restart Claude Code, then retry.
   Independent tasks run in parallel waves of up to `min(maxParallel, packMaxParallel)`; the quality gates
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
`text`, `commands`, `acTag`, `testGlobs`, `packMaxParallel`, and from the repository config `maxParallel`
and `gateMinutes` when set, and `extensions` = `{ extraReviewers }` when the repository has them — those
reviewers then review next to the pack reviewer, and their findings go through the same verifier.
`requireAc: false` goes in only when the user says the spec has no criteria to number.

## 4. Run state and resume

🔴 **After every workflow return, whatever the `status`, write `<projectDir>/.superpowers/sdd/run-state.json`**
from the result — `status`, `route`, `tasks`, `head`, `range`, `openFindings`, `openQuestions`, `waves`,
`gates` — with `base` = `range.split('..')[0]` (the previous file's `base` when `range` is empty), and the call's args —
before you write the report. `--resume`, and every answer to a stopping report, starts a
fresh run from it with `args.resume = { approved, head, base, patches }`, `skipPlanReview: true`,
and the answer as `args.answers` or `args.truth`; approved tasks are skipped, so editing a later task of the
plan does not replay the earlier ones. The exact file, the args and the fallback to `resumeFromRunId` are in
[references/stop-report.md](references/stop-report.md).

## 5. Stop report

🔴 Read [references/stop-report.md](references/stop-report.md) before the first report of a run. One report
per return, delivered only in this session — never to Slack, mail or any other channel. It opens with the
header (`status`, `route`, `branch`, `range`, `tasks` with their commits, `gates`, `deferred`); then:

| `status` | What the report adds | The user answers |
|---|---|---|
| `done` | runs `superpowers:finishing-a-development-branch` (merge, push and PR declined), offers the extensions; ends with the branch and "not pushed" | — |
| `blocked` | each of `openQuestions` with its task and its ruling from `rulings` | `T<id>: <answer>` |
| `blocked`, ruling `no_ac_ids` | the spec has no `AC-` ids | `number them` or `no AC` |
| `blocked`, ruling `missing_commits` | the approved task whose commits left the branch | `restored` or `redo T<id>` |
| `contradiction` | per entry of `reconciled`: `claim`, `observed`, `verdict`, `confidence`, `evidence`, `staleSources`, `questions` | `T<id>: brief` or `T<id>: code` |
| `unstable` | the `unstable` tasks' `openFindings`, `parked` or `stalled` | `T<id>: fix`, `T<id>: park` or `stop` |
| `plan_rejected` | `planVerdict` summary and each finding in `openQuestions` | `fix plan` or `run as is` |

Each answer maps to `args.answers`, `args.truth` or `args.resume` as the reference sets out; then resume
(step 4). With `code` on a contradiction the brief is wrong: say so in the final report — the ticket's author
corrects it, and the repository's records stay as they are.

**Project extensions** — the `<project-extensions>` block in your context, when there is one:
- `texts`: write every text people will read (an MR or ticket description, a comment, a message) through
  that skill.
- After `done`, offer in the report, one line each, and run only what the user picks: `testing` (check
  the change on a test environment or a device), `finalReview` (instead of the pack's final review, when
  the user asks for a final review) and each `onDone` entry.
- `handoffs`: a specialist's **Hand-offs** line naming a key goes to the skill or agent mapped to it.
