---
name: ts-feature
description: >
  Single entry point for TypeScript and JavaScript feature work (Cloudflare Workers, React, Atlassian Forge,
  Node packages): size the change, then run the route it deserves — test-driven in this session for a small
  change, the session plus the verified review gate for a mid-size one, a plan through the ts-sdd workflow
  for a change that crosses a contract, a store or a platform binding. Use for "implement PROJ-123 …",
  "do task PROJ-123", "/ts-feature PROJ-123 <description>" in a project with a package.json.
---

# ts-feature

Runs one ticket end to end. It never pushes, never merges and never opens a pull request.

🔴 **Every run starts with the sizing gate in step 2**, and states the route it took in one line before work starts.

## 1. Resolve the inputs

- **Task key**: the first argument matching `taskKeyPattern` from `.claude/agentic-sdd-flow.json` (default
  `[A-Z][A-Z0-9]+-\d+`); else the current branch name; else ask.
- **Project**: the argument naming a project (a key in `projects` of the config or a directory under the
  repository root); `projectDir` is the directory holding its `package.json`. Ask if ambiguous.
- **Description**: the rest of the arguments.
- **Forced route** (optional): `--tier quick|light|mix|standard|deep`, or the user saying "just do it". An
  explicit route always wins over the gate.

## 2. Size the change and propose the route

Run the sizer (the core plugin root is named in the injected core contract; this pack's root in the
`<asf-pack name="asf-typescript">` tag):

```
python3 <core root>/bin/size.py --project-dir <projectDir> --pack-manifest <asf-typescript root>/pack.json \
  --brief '<description>' [--cap <routing.maxAutoTier>]
```

It prints `{ signals, route, ambiguous, reasons }` from the files the brief names and the pack's risk globs:
a contract (`openapi*`, `*.graphql`, `manifest.yml` scopes), a migration (D1 `migrations/`), a store schema,
a public or internal entry point (`src/index.ts`, `src/routes/**`, `src/handlers/**`), infrastructure
(`wrangler.*` bindings, CI, `vite.config.ts`). Take `route` as is; only when `ambiguous` is true, choose
between it and the next route up from the brief, at most two tool calls of reading. Then present, in at most
ten lines:

```
Sizing: 2 files in src/routes, new public route, no binding, no migration.
  A. quick     brainstorming → TDD in this session
  B. mix       A, then the ts-sdd review gate on the branch            ← recommended
  C. standard  plan → plan review → ts-sdd per task with review
Recommended B: a new public route that clients will read. Say A or C to override.
```

- 🔴 `routing` in `.claude/agentic-sdd-flow.json` (`default`, `maxAutoTier`, injected as `<routing-policy>`)
  outranks the sizer: never route above `maxAutoTier` on your own judgement — recommend the higher route in
  one line and continue at the ceiling. The policy limits routes, not agents: handing one job to
  `ts-tests-writer` or `ts-reviewer` is allowed at any route.
- Headless or non-interactive run: take the recommendation, state it, continue.
- One route up, never two, and only on evidence found during the run (a third production file, a binding or
  scope change, a `critical` review finding). Never down once a plan has run.
- 🔴 When the brief contradicts the repository (a test, a doc, an ADR, CI, the `manifest.yml`), dispatch
  `agentic-sdd-flow:evidence-reconciler` before anything changes that behaviour, and stop on `code` or
  `undecided` until the user rules.

## 3q. `quick` — test-driven in this session

1. `superpowers:brainstorming`; when it concludes spike or bounded, `superpowers:test-driven-development` in
   this session: a failing test for each behaviour the brief names (through the public entry point: the
   route, the component, the handler), then the code, then green. Test titles carry `AC-n:` when the brief
   has acceptance criteria.
2. No plugin agent and no workflow. The lint gate reports what each write adds; the language server reports
   type errors after every edit. Fix both as you go.
3. Before the commit: `npm run typecheck --if-present`, `npm run lint --if-present`, `npm test`.
4. Commit as `<TASK-KEY>: <Description>` on the current branch and report the branch.

## 3m. `mix` — the session writes it, the workflow gates it

1. `git -C <projectDir> rev-parse HEAD` → `base`.
2. Do the work as in **3q**, committing as you go.
3. `Workflow({ name: 'asf-typescript:ts-sdd', args: { project, projectDir, taskKey, mode: 'review', base, roles, extensions } })`
   — one whole-branch review by `ts-reviewer`, every critical/important finding and every `defect` through
   `findings-verifier`, one fix wave, a scoped re-review.
4. Continue at step 4.

## 3l / 3s. `light` and `standard` — a plan through the workflow

1. `standard`: `superpowers:brainstorming` with its approval gate; the spec gets an **Acceptance criteria**
   section of `AC-n` lines. `light`: skip it.
2. Write the plan as `<plansDir>/<YYYY-MM-DD>-<TASK-KEY>.md` (`superpowers:writing-plans` for `standard`, by
   hand and short for `light`): `### Task N` headings, a Files block, the test command and an `AC:` line per task.
3. `standard` only: dispatch `agentic-sdd-flow:plan-reviewer` with the plan and the spec, apply its critical
   and important findings, at most two rounds; then pass `skipPlanReview: true`.
4. `Workflow({ name: 'asf-typescript:ts-sdd', args: { project, projectDir, plan, spec, taskKey, mode, skipPlanReview, roles, commands, acTag, testGlobs, maxParallel, extensions } })`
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
