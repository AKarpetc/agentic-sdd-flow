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

## 1. Resolve the inputs

- **Task key**: the first argument matching `taskKeyPattern` from `.claude/agentic-sdd-flow.json` (default
  `[A-Z][A-Z0-9]+-\d+`); else the current branch name; else ask.
- **Project**: the argument naming a project (a key in `projects` of the config or a directory under the
  repository root); `projectDir` is the directory holding its `pyproject.toml` or `requirements*.txt`, or the
  folder of scripts the brief names. Ask if ambiguous.
- **Description**: the rest of the arguments.
- **Forced route** (optional): `--tier quick|light|mix|standard|deep`, or the user saying "just do it". An
  explicit route always wins over the gate.

## 2. Size the change and propose the route

Run the sizer (the core plugin root is named in the injected core contract; this pack's root in the
`<asf-pack name="asf-python">` tag):

```
python3 <core root>/bin/size.py --project-dir <projectDir> --pack-manifest <asf-python root>/pack.json \
  --brief '<description>' [--cap <routing.maxAutoTier>]
```

It prints `{ signals, route, ambiguous, reasons }` from the files the brief names and the pack's risk globs:
a contract (`openapi*`, `schemas.py`, `py.typed`), a migration (`alembic/`, `migrations/`, `*.sql`), a store
(`store.py`, `models.py`, `db.py`), a public or internal entry point (`__main__.py`, `cli.py`, `routes/`,
`jobs/`, `handlers/`), infrastructure (`Dockerfile`, `*.plist`, CI, deploy scripts). Take `route` as is; only when `ambiguous` is true, choose
between it and the next route up from the brief, at most two tool calls of reading. Then present, in at most
ten lines:

```
Sizing: 2 files in the package, new CLI subcommand, no store, no migration.
  A. quick     brainstorming → TDD in this session
  B. mix       A, then the py-sdd review gate on the branch            ← recommended
  C. standard  plan → plan review → py-sdd per task with review
Recommended B: a new subcommand whose output other tools read. Say A or C to override.
```

- 🔴 `routing` in `.claude/agentic-sdd-flow.json` (`default`, `maxAutoTier`, injected as `<routing-policy>`)
  outranks the sizer: never route above `maxAutoTier` on your own judgement — recommend the higher route in
  one line and continue at the ceiling. The policy limits routes, not agents: handing one job to
  `py-tests-writer` or `py-reviewer` is allowed at any route.
- Headless or non-interactive run: take the recommendation, state it, continue.
- One route up, never two, and only on evidence found during the run (a third production file, a schema or
  output-format change, a `critical` review finding). Never down once a plan has run.
- 🔴 When the brief contradicts the repository (a test, a doc, an ADR, CI, the README), dispatch
  `agentic-sdd-flow:evidence-reconciler` before anything changes that behaviour, and stop on `code` or
  `undecided` until the user rules.

## 3q. `quick` — test-driven in this session

1. `superpowers:brainstorming`; when it concludes spike or bounded, `superpowers:test-driven-development` in
   this session: a failing test for each behaviour the brief names (through the public entry point:
   `main(argv)`, the route, the job, the module's function), then the code, then green. Tests carry the id
   when the brief has acceptance criteria: `@pytest.mark.ac("AC-3")` under pytest, `test_ac3_…` under
   unittest (the `python-testing` skill).
2. No plugin agent and no workflow. The ruff gate reports what each write adds; the language server reports
   type errors after every edit. Fix both as you go.
3. Before the commit, with `{packRoot}` this pack's root: `python3 {packRoot}/scripts/pyrun.py build`, `lint`,
   `typecheck` and `test` (the `commands` of `pack.json`); a command that prints `not run: …` is reported as
   such, never as passed.
4. Commit as `<TASK-KEY>: <Description>` on the current branch and report the branch.

## 3m. `mix` — the session writes it, the workflow gates it

1. `git -C <projectDir> rev-parse HEAD` → `base`.
2. Do the work as in **3q**, committing as you go.
3. `Workflow({ name: 'asf-python:py-sdd', args: { project, projectDir, taskKey, mode: 'review', base, roles, extensions } })`
   — one whole-branch review by `py-reviewer`, every critical/important finding and every `defect` through
   `findings-verifier`, one fix wave, a scoped re-review.
4. Continue at step 4.

## 3l / 3s. `light` and `standard` — a plan through the workflow

1. `standard`: `superpowers:brainstorming` with its approval gate; the spec gets an **Acceptance criteria**
   section of `AC-n` lines. `light`: skip it.
2. Write the plan as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md` (`superpowers:writing-plans` for `standard`, by
   hand and short for `light`): `### Task N` headings, a Files block, the test command and an `AC:` line per task.
3. `standard` only: dispatch `agentic-sdd-flow:plan-reviewer` with the plan and the spec, apply its critical
   and important findings, at most two rounds; then pass `skipPlanReview: true`.
4. `Workflow({ name: 'asf-python:py-sdd', args: { project, projectDir, plan, spec, taskKey, mode, skipPlanReview, roles, commands, acTag, testGlobs, maxParallel, extensions } })`
   with `mode: 'light'` or leave it out for `standard`, and `roles`, `commands`, `acTag`, `testGlobs`,
   `maxParallel` from `pack.json` (or the resolve output). If the runtime does not know the name, the pack was
   installed during this session: ask the user to restart Claude Code.
5. `status: plan_rejected` → its `openQuestions` are the findings: fix the plan and rerun.

## 3d. `deep` — the design pipeline first

Run `Workflow({ name: 'agentic-sdd-flow:architecture-design', args: { …, text } })` as the core's
`architecture-design` skill describes, with `text` set to `workflowText` from this pack's `pack.json`; present
the proposals and stop until the user approves one; then continue at **3s** with the spec it wrote.

`extensions` is `{ extraReviewers }` from the `<project-extensions>` block in your context; leave it out when
there is none.

## 4. Act on the result

- `done` → `superpowers:finishing-a-development-branch`, declining merge, push and pull request; report the
  branch, the commit range and the deferred minors.
- `blocked` → show `openQuestions` and `rulings` verbatim, wait, rerun with `args.answers`.
- `unstable` → show the parked findings and `deferred`; ask whether to run another wave, park or stop.
- `contradiction` → show `reconciled` verbatim and rerun with `args.truth` once the user rules.

Always finish with the route you ran, the branch name and "not pushed". With a `<project-extensions>` block:
write text for people through `texts`; after `done`, offer `testing`, `finalReview` and each `onDone` entry in
one line each and run only what the user picks; route a specialist's hand-off key through `handoffs`.
