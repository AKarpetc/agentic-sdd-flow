---
name: py-feature
description: >
  Single entry point for Python feature work (packages, CLIs, scripts, HTTP services, data processing): size
  the change, then run the route it deserves — test-driven in this session for a small change, the session
  plus the verified review gate for a mid-size one, a plan through the py-sdd workflow for a change that
  crosses a contract, a store or a deployment. Use for "implement PROJ-123 …", "do task PROJ-123",
  "/py-feature PROJ-123 <description>" in a Python project.
---

# py-feature

Runs one ticket end to end. It never pushes, never merges and never opens a pull request.

🔴 **Every run starts with the sizing gate in step 2**, and states the route it took in one line before work starts.
The language-neutral procedure lives in the core plugin, under `<coreRoot>/skills/feature/references/`:
`sizing.md` (the gate), `acceptance-criteria.md` (EARS criteria, `AC:` lines, the trace) and `stop-report.md`
(run state, resume, the report). This skill adds what is specific to Python.

## 1. Resolve the inputs

- **Task key**: the first argument matching `taskKeyPattern` from `.claude/agentic-sdd-flow.json` (default
  `[A-Z][A-Z0-9]+-\d+`); else the current branch name; else ask.
- **Project**: the argument naming a project (a key in `projects` of the config or a directory under the repository
  root); `projectDir` is the directory holding its `pyproject.toml` or `requirements*.txt`, or the folder of
  scripts the brief names. Ask if ambiguous.
- **Description**: the rest of the arguments.
- **Forced tier** (optional): `--tier quick|light|mix|standard|deep`, or the user saying "just do it". An
  explicit tier always wins over the gate.
- **`--resume`**: continue the stopped run recorded in `<projectDir>/.superpowers/sdd/run-state.json` — skip
  sizing and go to step 4.
- **Resolve output**: when `/agentic-sdd-flow:feature` handed over, reuse its `bin/resolve.py` output. Called
  directly, run it once, with the core root named in the `<core-contract>` block ("agentic-sdd-flow plugin root"):
  `python3 <coreRoot>/bin/resolve.py --project-dir <projectDir> --pack asf-python --pack-tag '<asf-pack … />'`.
  It gives `coreRoot`, `pack.manifest`, `routing` and `workflowArgs` — the pack's roles, wording, commands, AC
  tag, test globs and parallelism, ready to spread into every workflow call below.
- **Models by stage**: with a `<models-policy>` block in the context, or when the user names a model for a stage, read
  `<coreRoot>/skills/feature/references/models.md` now: it says who reviews the plan, writes the code and reviews the
  branch on every route below, `quick` included.

## 2. Size the change and propose the route

🔴 Read `<coreRoot>/skills/feature/references/sizing.md` and run its gate: `bin/size.py` with
`--pack-manifest <pack.manifest>`, the model judging only when the script returns `ambiguous`, then the sizing
block. The pack's risk globs: a contract (`openapi*`, `schemas.py`, `py.typed`), a migration (`alembic/`,
`migrations/`, `*.sql`), a store (`store.py`, `models.py`, `db.py`), a public or internal entry point
(`__main__.py`, `cli.py`, `routes/`, `jobs/`, `handlers/`), infrastructure (`Dockerfile`, `*.plist`, CI, deploy
scripts). The lookup that may settle an ambiguous result is one LSP query or one Grep for the symbol the brief
names. No route has a measured cost for Python yet: quote `unmeasured`.

```
Sizing (size.py): 2 files in the package, new CLI subcommand, no store, no migration — mix, not ambiguous.
  A. quick     brainstorming → TDD in this session                       unmeasured
  B. mix       A, then the py-sdd review gate on the branch             unmeasured   ← recommended
  C. standard  plan → plan review → py-sdd per task with review         unmeasured
Recommended B: a new subcommand whose output other tools read. Say A or C to override.
```

- The routing policy limits routes, not agents: handing one job to `py-tests-writer` or `py-reviewer` is allowed at
  any route.
- 🔴 When the brief contradicts the repository (a test, a doc, an ADR, CI, the README), dispatch
  `agentic-sdd-flow:evidence-reconciler` before anything changes that behaviour, and stop on `code` or
  `undecided` until the user rules.

## Acceptance criteria, plan tasks and tests

Every design or spec ends with numbered EARS criteria and every plan task with an `AC:` line, as
`<coreRoot>/skills/feature/references/acceptance-criteria.md` sets out. A test written for a criterion carries its
id as `@pytest.mark.ac("AC-3")` under pytest, or in its name, `test_ac3_…`, under unittest (the `python-testing`
skill).

## 3q. `quick` — test-driven in this session

1. Record the branch point: `git -C <projectDir> rev-parse HEAD` → `base`.
2. `superpowers:brainstorming`, its design ending in `## Acceptance criteria`; when it concludes spike or bounded,
   `superpowers:test-driven-development` in this session: a failing test for each criterion (through the public
   entry point: `main(argv)`, the route, the job, the module's function), then the code, then green, each test
   tagged with its id.
3. No plugin agent and no workflow — unless models by stage are in force (step 1): then `code` and `finalReview`
   go to the agents `models.md` names, and the review comes before the report. The ruff gate reports what each
   write adds; the language server reports type errors after every edit. Fix both as you go.
4. Before the commit, with `{packRoot}` this pack's root: `python3 {packRoot}/scripts/pyrun.py build`, `lint`,
   `typecheck` and `test` (`workflowArgs.commands`); a command that prints `not run: …` is reported as such, never
   as passed.
5. Stage the change and trace it before the commit (acceptance-criteria.md, *Trace before the commit*):
   `python3 <coreRoot>/bin/trace.py --spec <design file> --diff <base> …`; each `AC-n has no test` gets its test first.
6. Commit as `<TASK-KEY>: <Description>` on the current branch, report the branch and "not pushed", and stop.

If a third production file opens, or brainstorming concludes the change is not bounded, escalate to `mix` and say so.

## 3m. `mix` — the session writes it, the workflow gates it

1. Record the branch point first: `git -C <projectDir> rev-parse HEAD` → `base`.
2. Do the work as in **3q** (brainstorming → test-driven development → trace), committing as you go.
3. Gate it, with the design file as `spec` so the final review traces the criteria:
   `Workflow({ name: 'asf-python:py-sdd', args: { ...workflowArgs, project, projectDir, taskKey, mode: 'review', base, spec } })`
   — one whole-branch review by `py-reviewer`, every critical/important finding and every `defect` through
   `findings-verifier`, one fix wave, a scoped re-review.
4. Continue at step 4 (run state and resume).

## 3l. `light` — plan, then the light workflow

1. Skip brainstorming. Write the plan yourself as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md`: `### Task N`
   headings, a Files block, the test command and an `AC:` line per task. Do **not** dispatch `plan-reviewer`.
2. `Workflow({ name: 'asf-python:py-sdd', args: { ...workflowArgs, project, projectDir, plan, taskKey, mode: 'light' } })`
   — each task test-first, then one whole-branch review with one fix wave.
3. Continue at step 4 (run state and resume).

## 3s. `standard` — spec, plan, one plan review, full workflow

Steps 1–3 follow `<coreRoot>/skills/feature/references/standard-route.md`.

1. A brief that states the behaviour completely (endpoints, statuses, rules) gets its spec with
   `## Acceptance criteria` written directly, without the brainstorming questions; otherwise
   `superpowers:brainstorming` with its approval gate. If it concludes spike or bounded, drop to `quick`.
2. `superpowers:writing-plans`, with an `AC:` line on every task and tasks sized as the reference sets out; save
   the plan as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md` and do not show its Execution Handoff menu.
3. One plan review: dispatch `agentic-sdd-flow:plan-reviewer` with the plan, the spec and `coreRoot`, and tell it
   to run `python3 <coreRoot>/bin/trace.py --spec <spec> --plan <plan>`. A second round only for critical or
   important findings, from a fresh `plan-reviewer` with the prior verdict in its prompt. When it approves, pass
   `skipPlanReview: true`.
4. `Workflow({ name: 'asf-python:py-sdd', args: { ...workflowArgs, project, projectDir, plan, taskKey, spec, skipPlanReview: true } })`.
   On a plan of six tasks or more, independent tasks run in parallel waves of up to `min(maxParallel, packMaxParallel)`. If the runtime does not
   know the name, the pack was installed during this session: ask the user to restart Claude Code. Continue at step
   4 (run state and resume).

## 3d. `deep` — the design pipeline first

Run `Workflow({ name: 'agentic-sdd-flow:architecture-design', args: { …, text } })` as the core's
`architecture-design` skill describes, with `text` set to `workflowArgs.text`; present the proposals and stop
until the user approves one; then continue at **3s** with the spec it wrote.

`workflowArgs` comes from `bin/resolve.py` (step 1): `coreRoot`, `packRoot`, `roles` (with `gapTests`), `text`,
`commands`, `acTag`, `testGlobs`, `risk`, `packMaxParallel`, and from the repository config `maxParallel` and
`gateMinutes` when set, and `extensions` = `{ extraReviewers }` when the repository has them.

## 4. Run state and resume

🔴 **After every workflow return, whatever the `status`, write `<projectDir>/.superpowers/sdd/run-state.json`**
before the report, with `call.name` = `asf-python:py-sdd`. `--resume`, and every answer to a stopping report,
starts a fresh run from it with `args.resume`, `skipPlanReview: true` and the answer as `args.answers` or
`args.truth`. The file, the args and the fallback to `resumeFromRunId` are in
`<coreRoot>/skills/feature/references/stop-report.md`.

The active-pack mark names the run's packs for the hooks; the `quick` route does not mark. `<runId>` is
`<TASK-KEY>-<UTC yyyymmddHHMM>`, taken once and kept as `runId` in `run-state.json` so `--resume` reuses it.

- Mark right before every `asf-python:py-sdd` call: the step 1 resolve command plus `--mark-active <runId>` and
  one `--mark-file <path>` per plan task file (on `mix`, per file of `git diff --name-only <base>`). Exit 3
  means another run holds the project.
- On exit 3 show the stderr message and stop; the user may release a stale run with the `--clear-active`
  command it names. Never run that command on your own.
- Refresh it with the same command after every workflow return.
- Clear it on `done`, `partial` or an error:
  `python3 <coreRoot>/bin/resolve.py --project-dir <projectDir> --clear-active <runId>`.

## 5. Stop report

🔴 Read `<coreRoot>/skills/feature/references/stop-report.md` before the first report of a run and render every
report from it: one per return, only in this session; `done` runs `superpowers:finishing-a-development-branch`
and ends with the branch and "not pushed"; each stopping status lists its decisions with their exact answer
forms. With a `<project-extensions>` block: `texts`, `testing`, `finalReview`, `onDone` and `handoffs` as that
file sets out.
