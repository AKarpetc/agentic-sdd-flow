# Sizing a change

The gate must be cheaper than the work it routes. `bin/size.py` of the core counts the signals below from the
plan's Files blocks (before a plan: the repository paths the brief names, then the pack's `riskKeywords`) and
applies the thresholds; you judge only when it returns `ambiguous`. Same brief, plan and commit, same route.

## Signals and thresholds

The route is the **highest** tier any row gives. `light` never comes from the script — only from `--tier light`.

| Question | Signal `size.py` counts | Route |
|---|---|---|
| **Blast radius** | distinct production files (the pack's `testGlobs` excluded) | ≤ 2 → `quick` · 3–5 → `mix` · > 5 → `standard` |
| **Surface** | a path matching `risk.contract` (`*.proto`, a contracts project) | `deep` |
| | a **new file** matching `risk.publicEntry` or `risk.internalEntry` (`Create:` in the plan, or not on disk) | `mix` |
| **Data** | a path matching `risk.store` (a `DbContext`, `Entities/`) | `standard` |
| | a path matching `risk.migration` (`Migrations/`, `*.sql`) | `deep` |
| **Reach** | ≥ 2 projects (nearest ancestor holding a `projectMarkers` file: `*.sln`, `*.slnx`) or a path matching `risk.infra` | `deep` |
| **Specification** | not counted — the one question you answer when the result is ambiguous | — |

An edit of an existing controller or handler is listed in `reasons` and does not raise the route: changing a
status code or a guard adds no surface a consumer did not have. A new action inside an existing controller is
caught by the file count. `risk.migration` is `deep` every time: the script cannot tell a migration of
existing rows from a new table.

## Ambiguous results

`ambiguous: true` comes with `candidates`, two routes, when a count is within one of a threshold that changes
the route, when the signals come from brief keywords only, or when the brief names a risk keyword its paths do
not show and that keyword would raise the route. A single candidate is never ambiguous. Choose between the candidates,
never outside them, by **Specification**: the *what* is decided (a stated rule, a named method, a fixed
shape) → the lower one; the brief asks you to choose a structure ("design it so that…", "make it
extensible") → the higher one. One repository lookup may settle it; that is the second of the gate's two
tool calls.

## Guards

- **One tier up, never two.** A brief that only *smells* big is not evidence; escalation needs a signal the
  run found (a plan file count, a contract or migration path, a `critical` review finding).
- **The gate is reversible upwards, not downwards.** Cheap first, escalate on evidence.
- **The repository's `routing.maxAutoTier` caps the result** (`--cap`); `capped_from` names the route the
  signals asked for, which you recommend in one line while the run continues at the cap. A `light` cap
  returns `quick`, the highest automatic route below it.

## Worked examples

`size.py` output on the plans in `tests/fixtures/size/plans/`.

| Brief | Signals | Route |
|---|---|---|
| "`GET /orders/{id}` returns 500 when the order is missing — should be 404" | 1 file, an edit of an existing controller, one project | `quick` |
| "Add `GET /api/customers/{id}/orders/total`, sum through the repository, logic in the service layer" | 4 files, one project; the controller already exists | `mix` |
| "Cancel an order: 204/409/404, persist the status, publish to an outbox others can read" | 8 files, a `DbContext` edit, a new handler | `standard` |
| "Add promotions to pricing, configurable by marketing, new kinds addable without touching the calculation" | 9 files, no risk path, one project | `standard` |
| "Move catalog search onto the search service's gRPC contract and keep the mobile wire format" | a contracts project, two solutions | `deep` |
| "Add an `Archived` flag to orders with a migration and a backfill" | a migration, an entity | `deep` |

## What each route costs — measured, not projected

Benchmark `evals/benchmark`, 2026-09-07, Opus 5, one session per cell, the same fixture solution and the
same hidden HTTP acceptance for both arms. **Show these numbers in the proposal; mark anything else
`unmeasured`.**

| Task | Class | superpowers (route A) | plugin route, as run | Quality difference |
|---|---|---|---|---|
| T5 | simple, 1 file | **$2.23 / 3.8 min**, 5/5 | `light` $7.38 / 16.1 min, 5/5 | none — same 4 files, same 7 tests, both with an endpoint test |
| T1 | medium, ~4 files | **$2.41 / 3.9 min**, 4/4 | `light` $9.32 / 21.7 min, 4/4 | baseline wrote the endpoint test, the plugin's `tests-writer` did **not** |
| T6 | complex, 16 files, state machine + idempotency + audit | **$4.30 / 7.4 min**, 10/10 | `standard` $31.51 / 73.4 min, 10/10 | parity: both closed the transition race (global gate vs per-order gate), 34 vs 36 tests, both +0 violations |

Ranges to quote for a route that has no measurement at this size:

| Route | Agents dispatched | Typical wall | Typical cost |
|---|---|---|---|
| A `superpowers` | 0 plugin agents (rules held by the hooks) | 4–8 min | ≈ $2–4 |
| B `mix` | 1 reviewer + 1 verifier per finding + at most 1 fix pass | + 8–15 min | + $4–7 |
| C `light` | 2 per plan task + 1–2 whole-branch | 20–25 min | ≈ $8–14 |
| C `standard` | 5–7 per plan task + plan review + final | 60–75 min | ≈ $25–32 |
| C `deep` | + 9 (compact) or + 17 (full) before a line of code | + 20–60 min | + $15–40 |

**Why C is so much slower is not I/O.** On T6 the plugin session spent 71.6 of its 73.4 wall minutes inside
model inference (`duration_api_ms`), across 26 serial agent dispatches; Roslyn bound correctly and `dotnet`
ran nine times. The baseline spent 6.9 of 7.4 minutes the same way, in **one** session with no subagent at
all. So the cost of route C is the cost of re-establishing context 26 times — each agent reads the rules,
the skill and the code again before it can act — not of waiting on tools. Fewer, larger agents is the only
lever that moves it; parallelism would move wall clock but not cost, and is unsafe in one working
directory (two implementers committing to the same branch).

A `standard` run on a `quick`-sized change is the expensive mistake the gate exists to prevent: the
0.2.7 measurement paid $31.95 and 34 minutes for a change the baseline delivered for $8.33 in 11. The
milder version is real too: on T5 the gate chose `light` because the test project was empty, and paid
$7.38 and 16 minutes for the tree the superpowers flow produced for $2.23 in 4 — same files, same tests.
