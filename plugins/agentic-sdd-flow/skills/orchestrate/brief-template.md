# <KEY>: <ticket title>

Worker brief. The worker reads it before anything else; the launch prompt adds who it is, its worktree and
branch, the hub steps and the report format. Fill every section; write "none" where a section is empty.

## Task and acceptance criteria

<What to build or fix, in two to five sentences, from the ticket.>

- AC-1: When <trigger>, the <system> shall <response>.
- AC-2: …

## Context from the code

- Files to change: `<path>` — <what is there now>.
- Patterns to follow: `<path>` — <the neighbouring code that does the same kind of thing>.
- Tests to extend: `<path>` — <the test class or file and its style>.
- Build: `<command>`. Tests: `<command>`.

## Decisions

<What the orchestrator and the user already settled: the approach, names, what is out of scope. The worker
does not reopen these; a decision that turns out wrong in the code is a hub question, not a change of plan.>

## Constraints

- Route: `<routing default>`, at most `<routing cap>` (the repository's routing policy).
- Test first: a failing test for each criterion, then the code.
- Commit message: `<the repository's format>`. Commit only in the worktree, on its branch.
- Do not push, merge, deploy or publish. Do not add a dependency the brief does not name.
- <Anything else: files not to touch, time budget, platform limits.>

## Done when

- Every criterion has a test that failed before the change and passes after it.
- `<build command>` and `<test command>` are green; their output tails are in the report.
- The work is committed on the branch; nothing is pushed.
- The report is written and `done` is posted to the orchestrator.

## Memory

<What the orchestrator knows that the code does not show: facts from earlier tasks, traps in this repository,
the people or systems involved. "none" when there is nothing.>

## Rules

Claude worker: the plugin injects the core contract, the pack's rules contract and the project overlay at
session start. List only the repository's own rule files to read: `<path>` (`CLAUDE.md`, `AGENTS.md`,
`.claude/rules/*.md`).

Antigravity worker: paste each in full below; the worker gets no other copy.

### Core contract

<The full text of `<coreRoot>/rules/CORE-CONTRACT.md`.>

### Pack rules contract

<The full text of `<packRoot>/rules/RULES-CONTRACT.md`.>

### Project overlay

<The full text of the project overlay (`overlayContract`, default `.claude/rules/OVERLAY-CONTRACT.md`), or
"none".>
