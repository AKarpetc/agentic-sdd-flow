# The `standard` route before the workflow

What the top session does on `standard` between sizing and the `sdd` workflow call: spec, plan, plan review.
Every pack's entry skill follows it in its section 3s.

## Spec

When the ticket or brief already **states the behaviour completely** — every endpoint or entry point it
changes, the statuses or results each returns, the rules it enforces — skip the `superpowers:brainstorming`
questions and approaches. Write the spec yourself: the brief restated as the design, ending in
`## Acceptance criteria` with numbered EARS criteria (acceptance-criteria.md). Then go straight to the plan.

Brainstorm only when the brief leaves the behaviour open. A single open point is one question to the user, not
a brainstorming session.

## Plan

`superpowers:writing-plans`, with an `AC:` line on every task. Size tasks by behaviour: one task is one
implementer run, one commit, one verification. Do not split a task for size below about 150 changed production
lines unless it touches more than 12 files — every extra task buys another implementer run and its context.

## Plan review — one round, a second only for critical or important findings

1. Dispatch `agentic-sdd-flow:plan-reviewer` with the plan, the spec and `coreRoot`, and tell it to run
   `python3 <coreRoot>/bin/trace.py --spec <spec> --plan <plan>`: on exit code 1 each printed line is an
   important finding of area `traceability`.
2. Approved, or minor findings only: apply the minors you agree with and execute. No second round.
3. Critical or important findings: apply them to the plan, then dispatch a fresh
   `agentic-sdd-flow:plan-reviewer` with the prior verdict (its findings JSON) in the prompt, asking it to
   verdict those ids first. Never `SendMessage` to the first reviewer: its context carries the whole first
   review and costs more than a fresh one.
4. After the second round, apply what it returns and execute. Only an unresolved `critical` (a task that cannot
   be implemented as written) buys a third round; say so in one line.

When the plan is reviewed here, pass `skipPlanReview: true` to the workflow so its own Plan review phase does
not review the same plan again.
