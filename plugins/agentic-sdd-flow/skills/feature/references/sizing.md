# Sizing a change

Every pack's entry skill runs this gate in its step 2, before any work. Running the full route on a one-file
change costs five to ten times what the change is worth; running the inline route on a cross-service change
ships an unreviewed design. State the route you picked in one line before work starts.

## The gate

🔴 **The gate spends at most two tool calls, then the sizing block.** The first is the sizing script:

```
python3 <coreRoot>/bin/size.py --pack-manifest <pack.manifest> --project-dir <projectDir> \
  --brief '<description>' [--plan <plan.md>] [--cap <routing.maxAutoTier>]
```

`coreRoot`, `pack.manifest` and `routing` come from the resolve output. The script counts production files,
projects and the pack's risk globs and prints `{ signals, route, ambiguous, candidates?, capped_from?, reasons }`.
`route` is the recommendation: `quick` → A, `mix` → B, `standard` or `deep` → C.

- `ambiguous` false → take `route`; no judgement of yours.
- `ambiguous` true → choose between the two `candidates` only, by the Specification question below; the
  second tool call may be one lookup that settles it (one Grep for the symbol the brief names, or the pack's
  entry-point lookup).
- `capped_from` → the signals asked for more than `routing.maxAutoTier`: recommend that route in one line,
  say what it would buy, and continue at `route` until the user answers.
- Quote `reasons` in the Sizing line.

Reading the code is the work of the route you pick, not of the gate — the gate must be cheaper than the work.

## Signals and thresholds

`size.py` counts the signals below from the plan's Files blocks (before a plan: the repository paths the brief
names, then the pack's `riskKeywords`). The route is the **highest** tier any row gives. `light` never comes
from the script — only from `--tier light`. Same brief, plan and commit, same route.

| Question | Signal `size.py` counts | Route |
|---|---|---|
| **Blast radius** | distinct production files (the pack's `testGlobs` excluded) | ≤ 2 → `quick` · 3–5 → `mix` · > 5 → `standard` |
| **Surface** | a path matching `risk.contract` (a schema or interface other services compile against) | `deep` |
| | a **new file** matching `risk.publicEntry` or `risk.internalEntry` (`Create:` in the plan, or not on disk) | `mix` |
| **Data** | a path matching `risk.store` (a persisted model or its mapping) | `standard` |
| | a path matching `risk.migration` (a schema migration, a `*.sql` script) | `deep` |
| **Reach** | ≥ 2 projects (nearest ancestor holding one of the pack's `projectMarkers`) or a path matching `risk.infra` | `deep` |
| **Specification** | not counted — the one question you answer when the result is ambiguous | — |

An edit of an existing entry point is listed in `reasons` and does not raise the route: changing a status code
or a guard adds no surface a consumer did not have. A new entry inside an existing file is caught by the file
count. `risk.migration` is `deep` every time: the script cannot tell a migration of existing rows from a new table.

## Ambiguous results

`ambiguous: true` comes with `candidates`, two routes, when a count is within one of a threshold that changes
the route, when the signals come from brief keywords only, or when the brief names a risk keyword its paths do
not show and that keyword would raise the route. A single candidate is never ambiguous. Choose between the
candidates, never outside them, by **Specification**: the *what* is decided (a stated rule, a named function, a
fixed shape) → the lower one; the brief asks you to choose a structure ("design it so that…", "make it
extensible") → the higher one.

## The proposal

**Present three routes with what each costs, recommend one, and say why** — at most ten lines, before any
work starts:

```
Sizing (size.py): 4 production files, one project, no risk path — mix, not ambiguous.
  A. superpowers      brainstorming → TDD in this session, no plugin agent    <cost>
  B. mix              A, then the plugin's verified review gate on the branch  <cost>   ← recommended
  C. agentic (light)  plan → the pack's sdd workflow, per task + review        <cost>
Recommended B: one project, but an entry point others call changes; the review, the defect floor and the
verifier are what B adds over A. Say A or C to override.
```

- 🔴 **A repository's routing policy outranks the script.** `routing` in `.claude/agentic-sdd-flow.json`
  (`default`, `maxAutoTier`) is injected as a `<routing-policy>` block and comes back in the resolve output.
  Where it is set, `default` is what you take unless the signals demand more, and you **never** route above
  `maxAutoTier` on your own judgement. The policy never suspends a mandatory route and never suspends the
  rules. **It limits routes, not agents**: handing one job to the agent that owns it — the pack's tests
  writer or reviewer, the `architecture-design` workflow for a design question, `debugger` for a root cause —
  is allowed at any tier; what the ceiling stops is buying a plan-driven workflow's whole agent chain unasked.
- **The user's answer wins**, including "just do it" (→ A) and `--tier quick|light|mix|standard|deep` (→ that
  route).
- **Non-interactive or headless run** (no human to answer, a benchmark, a `-p` session): take the
  recommendation, state it in one line, continue. Never block on the menu.
- **Costs are measured, never invented.** Quote the pack's measured figures when its entry skill names a
  sizing reference that has them; otherwise write `unmeasured`.

## Guards

- **One tier up, never two**, and only on evidence the run found — a brief that only *smells* big is not:
  - A → B when the change turns out to touch a third production file or a behaviour another component reads;
  - B → C when a task needs a migration, a contract change, or the review finds a `critical`;
  - C → `deep` **only with the user's word**.
  Rerunning `size.py --plan` on a plan you wrote is such evidence.
- **Reversible upwards, not downwards.** Cheap first; once a plan or the design pipeline has run, it is executed.
- **The repository's `routing.maxAutoTier` caps the result** (`--cap`); `capped_from` names the route the
  signals asked for, which you recommend in one line while the run continues at the cap. A `light` cap
  returns `quick`, the highest automatic route below it.
