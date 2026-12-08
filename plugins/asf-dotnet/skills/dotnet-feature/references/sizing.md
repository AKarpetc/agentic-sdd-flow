# Sizing a change — .NET specifics

The gate, the thresholds and the guards are the core's: `<coreRoot>/skills/feature/references/sizing.md`. This
file adds what `asf-dotnet/pack.json` feeds them and what the routes cost on .NET.

## The pack's risk paths

| Signal | Matches in a .NET repository |
|---|---|
| `risk.contract` | `*.proto`, a contracts project |
| `risk.publicEntry` / `risk.internalEntry` | a new file under `Controllers/`, `*Endpoints*.cs`, `*Handler*.cs`, `*Consumer*.cs` |
| `risk.store` | a `DbContext`, `Entities/` |
| `risk.migration` | `Migrations/`, `*.sql` |
| `risk.infra` | `Dockerfile`, `.helm/`, `*.gitlab-ci.yml`, `werf.yaml` |
| `projectMarkers` | `*.sln`, `*.slnx` — two solutions are two projects |

An edit of an existing controller or handler does not raise the route; a new action inside an existing
controller is caught by the file count. The lookup that may settle an ambiguous result is one Grep for the
symbol the brief names, or `roslyn-query.py <project> get_endpoint_map`.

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
