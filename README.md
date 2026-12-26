# agentic-sdd-flow

Spec-driven agentic development flow as a Claude Code marketplace of six plugins: the core, four language packs and a worker console.

| Plugin | What it ships |
|---|---|
| `agentic-sdd-flow` (core, `plugins/agentic-sdd-flow/`) | the deterministic test-first implement → review → verify → fix workflow (`sdd`), the design pipeline (`architecture-design`), finding verification, debugging, plan and design review, the core contract, the overlay and routing injection, project extensions, `html-docs`, `bin/resolve.py`, the `asf-hub` session hub (CLI and MCP server) and the `orchestrate` skill that runs tickets in parallel through worker sessions |
| `asf-dotnet` (.NET pack, `plugins/asf-dotnet/`) | opinionated C# conventions with a write gate, Roslyn-first specialist agents, the .NET skills, the `dotnet-feature` entry point and the `dotnet-sdd` alias of the core workflow |
| `asf-typescript` (`plugins/asf-typescript/`) | TypeScript and JavaScript: conventions for Workers, React and Forge, an ESLint write gate, typescript-language-server navigation, reviewer and tests-writer agents, the `ts-feature` entry point |
| `asf-swift` (`plugins/asf-swift/`) | Swift: conventions for XcodeGen iOS apps and SwiftPM packages, a syntax and lint write gate, sourcekit-lsp navigation, reviewer and tests-writer agents, the `swift-feature` entry point and the `ios-*` build, run, debug, e2e and screenshot skills |
| `asf-python` (`plugins/asf-python/`) | Python: conventions for packages, CLIs and scripts, a ruff write gate, pyright navigation, reviewer and tests-writer agents, the `py-feature` entry point |
| `asf-console` (`plugins/asf-console/`) | a local web page over the session hubs of this machine and of others over ssh: the workers they launched, their conversations, and answering, stopping and launching them ([docs/console.md](docs/console.md)) |

Each pack and the console depend on the core: installing one installs both. The TypeScript, Swift and Python packs' write gates are advisory: they report a violation and do not reject the write.

## Architecture

Several agent sessions work in parallel and one hub holds what they share; the owner steers them from Telegram or the
Claude app. Each part runs without a model unless a model is the point.

| Part | What it is | Where |
|---|---|---|
| Hub | SQLite store of sessions and their states, messages with read receipts, locks, worker runs, permission requests and side-effect receipts; one CLI and MCP server, `asf-hub` | `~/.agentic-sdd-flow/hub/hub.db` |
| Session hooks | record each Claude Code session's state in the hub, deliver its messages (`queue`, `steer`, `interrupt`), refuse a repeated MR or comment, put `agy` on `PATH` | the core's `hooks/hooks.json` |
| Project notes | handoffs, open questions and links to documents a session leaves for later ones; a new session starts with the list ([docs/orchestrate.md](docs/orchestrate.md#notes)) | `hub_note`, `hub_notes`, `asf-hub notes` |
| Telegram bot | `/status`, `/notes`, `/tell`, `/now`, `/stop`, `/orch`; Allow and Deny buttons on permission requests; one bot per project, kept alive by launchd | `asf-hub bot` |
| Console | a local page with the workers, their conversations and the owner's actions; kept alive by launchd | `asf-console`, `127.0.0.1:8766` |
| Orchestrator | one cheap long-lived Haiku session with only the hub: answers "status", hands out instructions, relays workers' questions; the hub wakes it, it never polls | `~/.agentic-sdd-flow/orchestrator-<name>/`, Remote Control |
| Models by stage | who plans, writes and reviews, by the project config or your word for this ticket; quotas are remembered ([docs/models.md](docs/models.md)) | `models` in `.claude/agentic-sdd-flow.json`, `bin/models.py` |
| Task file | what was done, decided and comes next, kept per task and brought back after a compaction and into a new session ([docs/task-context.md](docs/task-context.md)) | `taskContext` in `.claude/agentic-sdd-flow.json` |
| `orchestrate` skill | briefs tickets, launches workers in their own worktrees, reviews each branch with the pack's reviewer, reports | a Claude Code session in the project |
| Night runs | a task the hub starts at its time with nobody at the keyboard: wakes the Mac, keeps it awake, leaves a report and a note ([docs/night-runs.md](docs/night-runs.md)) | `night-run` skill, `asf-hub schedule` |
| Memory | one memory for every agent: a session starts with up to 8 facts of its repository, agents propose facts, a Haiku consolidator decides with rules the code enforces; `memory_recall`, `memory_propose`, `asf-hub memory` | `~/.agentic-sdd-flow/memory/memory.db` |
| Workers | Claude Code (`claude -p`, auto mode) and Antigravity (`agy acp` behind a gate that asks the owner before a push, an MR or a deploy); logs read into one event model; when the context fills, the supervisor has the worker write a handoff and starts a fresh successor | one git worktree per ticket |

Nothing is pushed, merged or published without the owner's yes to that action. Details:
[docs/orchestrate.md](docs/orchestrate.md) ([Russian](docs/orchestrate.ru.md)).

## Install and connect

### 1. Prerequisites (once per machine)

| Need | Check | Install |
|---|---|---|
| Claude Code, current release | `claude --version` | `claude update` |
| .NET SDK on PATH | `dotnet --version` | https://dot.net — the version your solutions target |
| Python 3.9+ | `python3 --version` | ships with macOS/Xcode tools; `apt install python3` on Linux |
| CWM.RoslynNavigator ≥ 0.8.0 | `dotnet tool list --global` | installed on first use by `roslyn-query.py`; or `dotnet tool install --global CWM.RoslynNavigator` — keep `~/.dotnet/tools` on PATH |
| superpowers plugin (brainstorming, writing-plans, SDD scripts) | `claude plugin list` | `claude plugin install superpowers@claude-plugins-official` |
| Git identity | `git config user.name` | the workflows commit on your behalf |

Optional: `node` (only for `node --check` in the test-suite), `uvx`/`npx` for the database MCP servers,
the `spec-coding` MCP server at user scope for the `spec-coding` skill, Node.js 22 with Google Chrome or
Playwright Chromium for the `html-docs` skill.

### 2. Install the plugin

Personal (user scope, every repository):
```
claude plugin marketplace add AKarpetc/agentic-sdd-flow
claude plugin install asf-dotnet@agentic-sdd-flow      # install the packs for your languages; each pulls in agentic-sdd-flow@agentic-sdd-flow
claude plugin install asf-typescript@agentic-sdd-flow
claude plugin install asf-swift@agentic-sdd-flow
claude plugin install asf-python@agentic-sdd-flow
claude plugin install asf-console@agentic-sdd-flow     # optional: the worker page
```

Team-wide: commit this to the repository's `.claude/settings.json` and every developer gets the
marketplace registered; each of them still runs the `install` line once, then restarts Claude Code.
```json
{
  "extraKnownMarketplaces": { "agentic-sdd-flow": { "source": { "source": "github", "repo": "AKarpetc/agentic-sdd-flow" } } },
  "enabledPlugins": { "agentic-sdd-flow@agentic-sdd-flow": true, "asf-dotnet@agentic-sdd-flow": true }
}
```

**Restart Claude Code after installing or updating.** Skills register live, but agents, workflows
and hooks are read at session start.

### 3. Verify

```
claude plugin list | grep -A4 "agentic-sdd-flow\|asf-dotnet"   # both enabled, the versions you expect
roslyn-query.py <project-or-solution> --status           # a JSON status line, loadSeconds > 0
```
In a new session the injected context must show one `<core-contract enforcement="mandatory">` block
(plus one `<overlay-contract>` inside it when the repository has an overlay), one `<asf-pack name="asf-dotnet" …/>`
tag and one `<rules-contract enforcement="mandatory">` block with the .NET rules. Ask the session to write a
`.cs` file with a primary constructor on a DI class in a repository whose DI classes use explicit
constructors: the hook must reject it with `[no-primary-ctor]`.
The `Agent` tool's list must contain `asf-dotnet:tests-writer`; a bare `tests-writer` means a
project-level `.claude/agents/` still shadows the plugin — remove it.

### 4. Connect a repository

Add the two consumer files (copy from `examples/overlay/`):

- `.claude/agentic-sdd-flow.json` — `projects` (name → solution path, what `roslyn-query.py <name>`
  resolves), `plansDir`, `adrDir`, `docsPaths`, `checks`, `extensions`, `overlayContract`.
- `.claude/rules/OVERLAY-CONTRACT.md` — facts about your systems; injected right after the plugin
  contract and never allowed to relax it.

Delete anything the plugin now provides: project-level copies of the rules, the agents with the same
names, the `roslyn-navigator.sh` script and the local rule hooks. Keep only company-specific skills
(the ones your `extensions` point at; the `connect-extension` skill wires one in and runs
`resolve.py --check`).

### 5. Wire the two things a plugin cannot ship

Roslyn fallback MCP server (the primary path is `roslyn-query.py` over Bash; the MCP server serves the
solution pinned by `bin/bind-roslyn.sh` and its tool names match the agents' allowlists):
```
claude mcp add -s user cwm-roslyn-navigator -e DOTNET_ROOT=/usr/local/share/dotnet -- <plugin checkout>/plugins/asf-dotnet/bin/roslyn-navigator.sh
# DOTNET_ROOT is the directory that holds the dotnet executable (`dirname "$(realpath "$(which dotnet)")"`)
```
Agent pulse in the status line (see *Agent pulse* below), in `~/.claude/settings.json`:
```json
{ "statusLine": { "type": "command", "command": "<plugin checkout>/plugins/agentic-sdd-flow/bin/agent-pulse.sh", "refreshInterval": 5 } }
```
`<plugin checkout>` is a git clone of this repository, not the version-numbered cache under
`~/.claude/plugins/cache/` — the clone path survives updates. Database access for the SQL agents
needs `ASF_POSTGRES_URI` or `ASF_MSSQL_*` in the shell (see *Databases*).

### 6. Update

Every runtime change ships as a new version: bump `version` in `plugins/<name>/.claude-plugin/plugin.json`
**and** in its entry of `.claude-plugin/marketplace.json` (and `pack.json` for a pack), push, then on each machine
```
claude plugin update agentic-sdd-flow@agentic-sdd-flow   # "already at the latest version" means the version was not bumped
claude plugin update asf-dotnet@agentic-sdd-flow
```
and restart. `claude plugin uninstall` + `install` is the fallback when the cache looks stale.

### Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| No `<core-contract>` or `<rules-contract>` block at session start | a plugin not enabled for this scope, or the session predates the install | `claude plugin list`; restart |
| Agents missing from the `Agent` tool, or bare names present | started before the install; a project `.claude/agents/` shadows the plugin | restart; delete the project copies |
| `cwm-roslyn-navigator` fails with ENOENT | the user-scope MCP entry still points at a deleted script | re-add it as in step 5 |
| `roslyn-query.py` returns an empty graph | wrong solution resolved (mis-bind), not clean code | pass the explicit `.sln` path; check `projects` in the config |
| `plugin update` says "already at the latest version" after a push | the version was not bumped | bump both manifests and push again |
| The write gate blocks a legacy file you only touched | it compares with `HEAD`; a genuinely new violation was introduced | fix it, or tune the check id in `checks` |

## Use

```
/agentic-sdd-flow:feature PROJ-123 add a paged brands endpoint to the orders service
/asf-dotnet:dotnet-feature PROJ-123 add a paged brands endpoint to the orders service   # the same, pack named
```
`feature` resolves the language pack with `bin/resolve.py` and hands over to the pack's entry skill.
Design (approval gate) → plan → `dotnet-sdd` workflow → branch, never pushed.

### The change is sized, and the route is proposed with its price

The entry skill runs `bin/size.py`, which counts the planned production files, the projects and the pack's
risk globs (contract, migration, store, entry point, infrastructure) and picks `quick`, `mix`, `standard` or
`deep` ([the thresholds](plugins/agentic-sdd-flow/skills/feature/references/sizing.md)); the model judges
only when the script returns `ambiguous`, and then only between its two `candidates`. The repository's
`routing.maxAutoTier` caps the result. The skill then **proposes three routes with what each costs and
recommends one** — it does not silently pick. A headless run takes the recommendation and says so; `--tier`
or one word from the user overrides it.

| Route | What runs | Measured (Opus 5, benchmark fixture) |
|---|---|---|
| **A `superpowers`** | brainstorming → test-driven-development in the session, **no plugin agent**; the rules still hold through the hooks | $2.23 / 3.8 min on the simple task, $4.30 / 7.4 min on the complex one |
| **B `mix`** | A, then `dotnet-sdd` in `mode: 'review'`: one whole-branch review, every finding through the verifier, one fix wave | + $4–7 |
| **C `agentic`** | `light` (plan → implement/tests per task + one branch review), `standard` (+ per-task review, verified fix loop), `deep` (`architecture-design` first) | $9.32 / 22 min (`light`), $31.51 / 73 min (`standard`) |

Recommend A for one or two files, B for a change inside one service that another service reads, C where a
mistake reaches another team: a store, a migration, an external contract, two or more projects. On the
measured tasks A and C delivered the same acceptance and the same defect closures — the plugin's value on
that fixture was the review, not the code, which is exactly what B buys.

When a brief says one thing and the repository another — the code, a test, a CI assertion, an ADR, a doc,
a comment, a consumer note — nobody picks a side: the implementer stops with the contradiction,
`evidence-reconciler` weighs every source (executed > decided > descriptive > intent) and returns `brief`,
`code` or `undecided` with an evidence table; `code` or `undecided` returns `status: 'contradiction'` and
the user rules. Its recall comes from `bin/evidence-index.py` — BM25 over the repository's *records* (docs,
ADRs, consumer notes, changelogs, CI files, and the XML docs and comments of `.cs`) through stdlib SQLite
FTS5, no server, no model, nothing leaving the machine — because the source that settles a contradiction is
usually worded differently from the ticket. Hits are leads the agent must open and read; see
[docs/vector-store-evaluation.md](docs/vector-store-evaluation.md) for why this and not Chroma or Pinecone,
and what would change that.

A review finding that describes a reproducible failure is a `defect`, and a `defect` is never below
`important` however soft the section it was written in; the verifier may raise a severity it can
reproduce, and a minor defect rides along with the next fix round instead of being deferred for ever.

Direct pieces: `/asf-dotnet:dotnet-code-review`, the `tests-writer` agent,
`Workflow({ name: 'asf-dotnet:dotnet-sdd', args: { project, projectDir, plan, taskKey, mode } })` — the
core `agentic-sdd-flow:sdd` with the pack's roles baked in; the core workflow takes them as `args.roles`.
On the architectural path the entry point can run `architecture-design` first (drivers → current C4 → three lens proposals → judge panel → threat model → data review; ADRs + spec after you approve). Every design artifact carries its diagrams as Mermaid fences (`plugins/agentic-sdd-flow/skills/architecture-design/references/sketch-conventions.md`), so a sketch is reviewable text in the merge request and importable into FigJam later. Direct call: `Workflow({ name: 'agentic-sdd-flow:architecture-design', args: { brief, projects, workDir, adrDir, specsDir, slug, roles: { security: 'asf-dotnet:security-auditor' } } })`.

Every stage has its own reviewer, and the author never reviews its own work: `design-reviewer`
verdicts the decision table after the judge panel (Design review) and the written spec after the
ADRs (Spec review, one fix pass by the spec author, scoped re-review); `plan-reviewer` gates the plan
inside `dotnet-sdd` before the first implementer run (Plan review — a critical or important finding
returns `status: plan_rejected` with the findings as open questions, the author fixes the plan and
reruns with `resumeFromRunId`); `code-reviewer` reviews each task that is not small and green (see `risk` below) and the whole branch, with
`findings-verifier` filtering noise before the fix loop. All three return the same verdict shape:
`approved`, severity-ranked `findings` with stable ids, and a scoped re-review on the next round.

When something does not work, the `debugger` agent runs before anyone changes code: it reproduces
the symptom, tests one hypothesis at a time with Roslyn, writes a regression test and a diagnosis
file, and returns a fix brief that `dotnet-implementer` executes. The `dotnet-sdd` workflow dispatches
it on its own in two places — when a task ends without a passing green run (Debug → Fix; for a
test-only task, Tests once more) and when a review fix round closes nothing (Debug before the next Fix).

The entry skill spreads `workflowArgs` from `bin/resolve.py` into every workflow call; it carries the pack's
roles, wording, traceability and gate settings and the repository's parallelism and gate budget:

| Arg | Meaning |
|---|---|
| `roles` | the agent per role (`implementer`, `reviewer`, `tests`, `gapTests`, …): repository extensions, then the pack, then the core fallbacks |
| `text` | the pack's `workflowText`, the language-specific wording of the prompts |
| `extensions` | `{ extraReviewers }` from the repository config; they review next to the pack reviewer |
| `packMaxParallel` | the pack's `maxParallel`; independent tasks run in waves of up to `min(maxParallel ?? 3, packMaxParallel)` |
| `waves` | `'auto'` (default) runs parallel waves only on a plan of six tasks or more, otherwise one task at a time in the main checkout with no worktree and no integrate agent; `'always'` or `'never'` decides regardless of the count |
| `maxParallel` | the repository's `maxParallel`, when set |
| `spec` | spec with `AC-n` acceptance criteria; Analyze returns the ids, and a spec without any stops the run before Implement |
| `requireAc` | `false` lets a spec without AC ids through (default `true` when `spec` is given) |
| `coreRoot` | the core plugin root; the plan reviewer and the final reviewer run `bin/trace.py` from it, and without it trace is recorded as `not run` |
| `acTag` | the pack's `acTag.pattern`, the regex that finds a criterion id in a test |
| `testGlobs` | the pack's test-file globs for `trace.py --tests` |
| `risk` | the pack's risk globs; in `standard` mode a code task skips the per-task review only when its first report is `done` without concerns (its informational `deviations` go to the final review and do not count), has red and passing green runs, names a tagged test in `acTests` for each of its AC ids except those the spec marks `(process)`, and it touches at most 5 files, none under `contract`, `migration`, `store`, `infra` or `publicEntry`. The skip is a ruling `stage: 'review', status: 'skipped'`, and the final review gets each skipped task's brief and report to review it in full. Without `risk` every task is reviewed |
| `models` | `{ <role or phase>: 'sonnet' \| 'opus' \| 'inherit' }`. Defaults: `implementer`, `reviewer`, `tests`, `gapTests`, `debugger`, `reconciler`, `planReviewer` inherit the session model; `analyze`, `integrate`, `gates` (and `gates.rerun`, which follows `gates`) and `final-rereview` run on `sonnet`; the verifier runs on `sonnet` for a minor or convention/style finding (`verifier.narrow`, or `verifier`, overrides it); a critical or important defect is always verified on the session model, and the final whole-branch review always runs on the session model at default effort |
| `taskReview` | `'always'` reviews every code task; default `'auto'` applies the skip above |
| `commands` | the pack's `coverageDiff` and `mutationDiff`; without both there is no Quality gates phase |
| `packRoot` | fills `{packRoot}` in those commands |
| `gateMinutes` | time budget per gate, default 15; a gate past it is `not run: budget` |
| `resume` | `{ approved: [{ id, commits }], head, base, patches }` from `run-state.json`: approved tasks whose commits are still on the branch are skipped; a stopped task applies its patch first |

Specs written by the entry skill list `## Acceptance criteria` as `AC-1…` in EARS form, every plan task names
its criteria on an `AC:` line, and every test for a criterion carries its id the pack's way (`[Trait("AC",
"AC-3")]` in .NET); the `quick` route runs `bin/trace.py` before its commit.

After every workflow return the entry skill writes `<projectDir>/.superpowers/sdd/run-state.json` (`status`,
`route`, `tasks`, `head`, `range`, `openFindings`, `openQuestions`, `waves`, `gates`) and shows one stop
report in the session: the route, status, branch, commit range, tasks, gates and deferred minors, and for
`blocked`, `contradiction`, `unstable` and `plan_rejected` every pending decision with the exact answer that
resumes the run (`T2: <answer>`, `T2: brief`, `T2: park`, `fix plan` …). An answer, or `--resume`, starts a
fresh run with `args.resume`, so approved tasks are not run again even after the plan was edited. `done` ends
with the branch name and "not pushed".

After the last task the gates run on the branch diff; surviving mutants and uncovered changed lines get one
`gapTests` wave and a rerun on those files, and what stays open reaches the final review as important findings.
The rerun decides only the gates whose failures it measured line by line; a gate it could not run, a complexity
failure and a failure without listed lines keep the first run's state.
The result's `gates` is `{ coverage, mutation, crap?, reason, survivors, uncovered, findings }`, each gate
`pass`, `fail` or `not run` — a gate that could not run is never `pass`.

`dotnet-implementer` works test-first: it writes the failing test, reports the red run, writes the code
and reports the green run with `passed: true`; a task never seen green ends `unstable`. A code task gets no separate `tests-writer` run; `tests-writer` takes
test-only and verification-only tasks and the `gapTests` role.

Plugin agents and workflows register at session start: restart Claude Code after installing or
updating the plugin.

## Agents

Workflow agents: `dotnet-implementer`, `findings-verifier`, `code-reviewer`, `plan-reviewer`, `design-reviewer`, `tests-writer`, `debugger`, `evidence-reconciler`, `design-simplicity`, `design-scalability`, `design-boundaries`, `design-judge`.
Specialists: `dotnet-architect`, `api-designer`, `grpc-contracts`, `ef-core-specialist`, `postgres-specialist`, `tsql-specialist`, `migration-reviewer`, `security-auditor`, `performance-analyst`, `concurrency-specialist`, `devops-engineer`, `build-error-resolver`, `refactor-cleaner`, `test-quality-auditor`, `docs-sync`.
The core ships `implementer` (the language-neutral test-first fallback for the implementer role), `findings-verifier`, `plan-reviewer`, `design-reviewer`, `debugger`, `evidence-reconciler`, the four `design-*` lenses and judge, `docs-sync`, `migration-reviewer` and `postgres-specialist` as `agentic-sdd-flow:<name>`; every other agent is in the .NET pack as `asf-dotnet:<name>`. None can dispatch other agents. Specialists end with a Hand-offs section using the keys listed under *Company overlay*; workflow agents return JSON instead.

## What the plugin enforces

The core injects `plugins/agentic-sdd-flow/rules/CORE-CONTRACT.md` (service first, minimal diff, process)
and the pack injects `plugins/asf-dotnet/rules/RULES-CONTRACT.md` (structure, C#, comments, tests,
delegation) into every session, subagent and plan-driven prompt; the read-only core agents
(`findings-verifier`, `plan-reviewer`, `evidence-reconciler`) get the contract and overlay paths instead of
their text. The pack's PostToolUse hook rejects newly introduced violations in `.cs`/`.csproj` files. Its **Delegation**
section is the dispatch policy: a whole job in a specialist's domain goes to that agent through the
`Agent` tool, and loading the matching skill inline instead counts as a violation. The write gate
compares against the committed version of the file and reports only newly introduced violations,
keyed by rule and message — a second occurrence of a violation the file already contains is not
blocked. `no-primary-ctor` follows the service: it does not block when most DI classes in the file's
git work tree already use primary constructors, unless `checks` sets it explicitly. Full rules: `plugins/asf-dotnet/rules/`.

Check ids you can tune per repository: `single-type-per-file`, `filename-parity`, `no-primary-ctor`, `no-ioptions`, `no-sync-over-async`, `no-async-void`, `no-datetime-now`, `no-moq`,
`no-null-guard`, `no-arg-do`, `no-task-fromresult-stub`, `prefer-init`, `fluentassertions-v7`, `no-artefact-comments`, `no-inline-comments`, `xmldoc-brevity`, `fluentassertions`.

## Company overlay

Everything specific to your systems lives in your repository, not in the plugin:

- `.claude/rules/OVERLAY-CONTRACT.md` — injected after the plugin contract.
- `.claude/agentic-sdd-flow.json` — `taskKeyPattern`, `plansDir`, `adrDir`, `docsPaths`,
  `projects` (name → solution), `checks` (`block|advisory|off` per id), `extensions` (`roles`,
  `extraReviewers`, `finalReview`, `onDone`, `testing`, `texts`, `contracts`, `handoffs` — hand-off key → your skill or agent; see [docs/extensions.md](docs/extensions.md)), `overlayContract`, `routing`. A
  top-level `handoffs` map from earlier versions is still read, with a warning.

`routing` is how a repository that has measured its own flows keeps the sizing gate on a leash:

```json
"routing": {
  "default": "quick",
  "maxAutoTier": "mix",
  "note": "Optional line appended to the injected policy — say why."
}
```

`default` is the route to take when nothing in the brief demands more; `maxAutoTier` is the highest route
the gate may choose on its own — above it the user has to say so. Both are injected as a
`<routing-policy>` block into the session and into every plan-driven prompt. It is a routing policy, not a
rules exemption: the conventions, the Write/Edit gate and the mandatory routes (review, test authoring,
contradiction) hold at every tier, and **dispatching one specialist agent for the job it owns is not a
route change** — the ceiling is about who runs the whole ticket. Leave the key out and the gate decides as
before.

`ASF_ROUTING_POLICY=off` in the environment ignores the block wherever it is set. Both eval harnesses set
it (together with `CLAUDE_PROJECT_DIR`, so a workspace cannot inherit the host repository's config at all):
they exist to measure the sizing gate, and a policy that decides for it would measure nothing.

Hand-off keys the plugin's agents use (map the ones you have in `extensions.handoffs`; unmapped keys are reported in plain words):

| Key | Meaning |
|---|---|
| `review-environment` | raise / redeploy a review environment for a branch |
| `alerts` | alert rules and their routing |
| `dashboards` | metrics dashboards and panels |
| `observability` | tracing / metrics instrumentation beyond dashboards and alerts |
| `db-schema` | schema changes owned outside EF Core (SSDT, DBA-managed scripts) |
| `service-tests` | a per-service test skill layered on top of `tests-writer` |
| `ci-pipeline` | pipeline definitions owned by a platform team |
| `secrets` | provisioning a secret in the secret manager |

See `examples/overlay/`.

## Roslyn

`roslyn-query.py <project-or-solution> <tool> '<json>'` (on PATH from the pack's `bin/`) runs one warm
navigator per solution. `bind-roslyn.sh <target>` pins the fallback MCP server
(`${CLAUDE_PLUGIN_DATA}/roslyn-solution`).

## Agent pulse (status line)

A long subagent run looks frozen: the parent session is blocked on the `Agent` call and cannot post
anything until it returns, and no hook fires on a timer. What can move is the status line, so the
plugin keeps an **agent pulse** for it. `PreToolUse`, `SubagentStart` and `SubagentStop` hooks record
every subagent's type, start time, tool count and last action (`Bash dotnet test`, `Edit
OrderServiceTests.cs`, `find_symbol OrderService`) in `~/.agentic-sdd-flow/pulse/<session>.json`;
`bin/agent-pulse.sh` renders it:

```
⟳ tests-writer 2m10s · Bash Run the tests (14)  |  ⟳ code-reviewer 0m40s · Read OrderService.cs (6)
```

A plugin cannot ship a `statusLine`, so wire it once in `~/.claude/settings.json` (the checkout
path survives plugin updates; `refreshInterval` keeps it ticking while the session waits):

```json
{
  "statusLine": { "type": "command", "command": "<plugin checkout>/plugins/agentic-sdd-flow/bin/agent-pulse.sh", "refreshInterval": 5 }
}
```

Finished agents stay visible as `✓ tests-writer 2m30s` for two minutes. The hook never blocks and
never writes to the model's context; a broken pulse costs nothing but the line.

## Usage journal

When a subagent finishes, the `SubagentStop` hook reads its transcript and appends one JSON line to
`~/.agentic-sdd-flow/usage/<session>.jsonl` (`ASF_USAGE_DIR` overrides the directory): the agent type, the
`runId` read from the project's `.superpowers/sdd/active-pack.json` (`null` without that file), and per model the input, cache-read, cache-write and output tokens with their cost. Prices come
from `plugins/agentic-sdd-flow/pricing.json`; a model missing there keeps its tokens with `costUsd: null`
and is reported as unpriced. An agent whose transcript cannot be read is recorded as `not measured`.

`bin/usage-report.py` summarises `--session <id>`, `--latest` (the newest journal) or `--run <id>` (the
records with that `runId` from every journal) as `--format md` (default: tokens, cost per model, top five agents),
`line` (the `Usage:` line of the stop report, naming the journal's session and the finish time of its newest
record) or `json`:

```
Agents: 3 (2 measured, 1 not measured) · cache 80% of input · $2.00 + unpriced: claude-opus-9 · session 7f3c2a · last finished 2026-12-18T15:05:38Z
```

Only subagents are counted, not the main session. Antigravity and Codex runs are not measured yet.

`bin/session-report.py [--days 14] [--save FILE] [--against FILE]` looks at a whole period instead: it counts sessions,
prompts, interrupts, compactions, tool errors and denials, skills, agents, hook times and cost over Claude Code's own
transcripts of every project on the machine. `--save` keeps the numbers as JSON, `--against` compares with saved ones per
day. Only counts and the first words of tool errors are kept, with secrets masked. Claude Code deletes a transcript after
30 days (`cleanupPeriodDays`).

## Session hub and orchestrator

`bin/asf-hub` is a session hub shared by parallel agent sessions on one machine: sessions and their states,
messages, locks on tickets and files, and the worker runs an orchestrator launches. It is a SQLite file
(`$ASF_HUB_DIR`, else `~/.agentic-sdd-flow/hub/hub.db`) and needs only `python3`. The core's `.mcp.json`
declares the `asf-hub` MCP server next to `postgres-mcp` and `mssql-mcp`, so every session with the plugin
gets the `hub_*` tools. A local page (`asf-hub ui`, `127.0.0.1` only) shows the sessions, runs, locks, notes and feed.

```
/agentic-sdd-flow:orchestrate ABC-1 ABC-2 ABC-3 --claude 2 --antigravity 1
```

The `orchestrate` skill briefs each ticket, launches Claude Code and Antigravity workers in their own
worktrees in auto permission mode, answers their questions, reviews each finished branch with the pack's
reviewer and reports per ticket; nothing is pushed. It needs an `orchestration` block in
`.claude/agentic-sdd-flow.json`. Setup, the config keys, the CLI and MCP reference and the safety rules:
[docs/orchestrate.md](docs/orchestrate.md) ([Russian](docs/orchestrate.ru.md)).

## Antigravity from the same sources

`asf-hosts sync` builds what Antigravity reads from the project's `.claude/`: `.agents/skills.json` pointing at
the Claude skills, rule symlinks in `.agents/rules/`, the pack rules, and a plugin with the project's subagents.
The core's PostToolUse hook reruns it after every edit under `.claude/{agents,skills,rules}/`. Setup, the rule
frontmatter both hosts read and the skill requirements: [docs/hosts.md](docs/hosts.md) ([Russian](docs/hosts.ru.md)).

## MCP servers

The core's `.mcp.json` declares three servers. `asf-hub` needs no setup; the two database servers are optional and give the SQL agents live schema and plan access. Both database servers are configured to fail closed when their environment variables are unset, and every other tool keeps working either way; the SQL Server server has been observed doing so, the Postgres server has not been exercised. Point them at a development database, never production.

| Server | Set | Access |
|---|---|---|
| `asf-hub` (core, `scripts/asf-hub.py mcp`) | nothing; optional `ASF_HUB_DIR` (database folder) and `ASF_HUB_SESSION` (default session name) | read-write on the local hub database through the `hub_*` tools — see [Session hub and orchestrator](#session-hub-and-orchestrator) |
| `postgres-mcp` ([crystaldba/postgres-mcp](https://github.com/crystaldba/postgres-mcp), MIT) | `ASF_POSTGRES_URI=postgresql://user:pass@host:5432/db` | `--access-mode=restricted`: read-only SQL, `explain_query` (with hypothetical indexes when `hypopg` is installed), index and health analysis |
| `mssql-mcp` ([@connorbritain/mssql-mcp-reader](https://github.com/ConnorBritain/mssql-mcp-reader), MIT, pinned to reader `0.6.1` over core `0.7.0`) | `ASF_MSSQL_SERVER`, `ASF_MSSQL_DATABASE`, `ASF_MSSQL_USER`, `ASF_MSSQL_PASSWORD`; optional `ASF_MSSQL_PORT` (default `1433`), `ASF_MSSQL_TRUST_CERT` (`true` for a self-signed dev certificate) | reader tier — the 14 read-only tools are the only ones registered, so no write or DDL tool is exposed; the one remaining execution path, `run_script`, runs only files under `SCRIPTS_PATH`, which is left unset |

Tools: `list_schemas`, `list_objects`, `get_object_details`, `execute_sql`, `explain_query`, `analyze_query_indexes`, `analyze_workload_indexes`, `analyze_db_health`, `get_top_queries` on Postgres; `list_tables`, `describe_table`, `read_data`, `explain_query`, `search_schema`, `profile_table`, `inspect_relationships`, `inspect_dependencies`, `list_databases`, `test_connection` and four config/script helpers on SQL Server.

For `explain_query` quality on Postgres enable `pg_stat_statements` and `hypopg` on that database.

Notes on the pins:

- `postgres-mcp` declares `mcp[cli]>=1.5.0` with no upper bound and breaks on the `mcp` 2.x rename of `FastMCP`, so the launch line adds `--with "mcp<2"`.
- The SQL Server server is the **reader-tier** package rather than the full `@connorbritain/mssql-mcp-server` plus `READONLY=true`. In the shared core, `READONLY=true` still registers and advertises every write and DDL tool and rejects them at call time; the reader package never registers them. `READONLY=true` is kept as a second layer. `SQL_AUTH_MODE` is forced to `sql` because the package defaults to interactive Azure AD, which opens a browser.
- Never install the unscoped npm package `mssql-mcp-server` — that name belongs to an unrelated author. The scoped `@connorbritain/*` packages are the right ones, and the repository has no root `package.json`, so `npx github:ConnorBritain/mssql-mcp-server#<sha>` cannot work.
- Both npm packages are pinned, because the code that runs lives in the core and the reader depends on it as a floating `^0.7.0`. An explicit `--package=<name>@<version>` overrides that range at install time, so the launch line names reader and core separately.
- The SQL Server server writes an audit log to `logs/audit.jsonl` under the working directory. Set `AUDIT_LOGGING=false` or `AUDIT_LOG_PATH` to move or silence it.
- A repository that never uses them can leave the `ASF_*` variables unset (the servers fail closed) or remove the two entries from its own `.mcp.json` override.

## Tests

```
python3 -m unittest discover -s tests -v
shellcheck -x -P SCRIPTDIR plugins/*/bin/*.sh scripts/*.sh
python3 scripts/sync-shared.py --check     # shared helpers and the dotnet-sdd alias match their sources
```

Standard-library `unittest` only (Python ≥ 3.9). `tests/` covers the write gate rule by rule and
end-to-end through stdin (including the committed-baseline diff and `checks` re-tiering), the
three injection modes and the navigator version note, the config loader, the Roslyn resolver /
pin / launcher scripts against a fixture repository, and a structural lint: manifests, hooks,
MCP entries, agent and skill frontmatter, navigator tool names, hand-off keys, README check ids,
relative links, the workflow scripts, the `dotnet-quality-gates` scripts (CRAP over a branch diff, Stryker survivors) and the `mr-size` script. `.github/workflows/tests.yml` runs the same on push.

Work distribution is pinned twice. Statically, `tests/test_manifest.py` asserts which agent each
workflow phase dispatches to (implementer never reviews, reviewer never implements, fan-out phases
run in parallel). Behaviourally, `evals/routing/` runs nine headless `claude -p` sessions inside a
copy of `evals/fixtures/orders-service` and checks the top-level dispatch: review → the
`dotnet-code-review` skill or `code-reviewer`, tests → `tests-writer`, a ticket → `dotnet-feature`,
a broken build → `build-error-resolver`, a slow query → the EF Core specialist, a cross-service
design → `architecture-design`, a migration → `migration-reviewer`, a Python edit → no plugin agent
at all, and a primary-constructor write → rejected by the gate. Each session costs about a dollar
and the fixture never needs the .NET SDK.

```
python3 evals/routing/run.py [--case NAME] [--workers 3] [--out DIR]
```

### Documents

| Document | What it holds |
|---|---|
| [benchmark-2026-09-07-results.md](docs/benchmark-2026-09-07-results.md) | the 0.2.8 measurement: 14 cells, what the routing fix bought, where the plugin earns its price and where it does not, and the verdict |
| [0.2.8-tiered-flow.md](docs/0.2.8-tiered-flow.md) | what 0.2.8 changed and why: the tier gate, the defect floor, the overhead cuts, the bottleneck analysis, context sharing and what transfers from LangGraph / CrewAI / AutoGen |
| [tuning-backlog.md](docs/tuning-backlog.md) | what to change next, in order, each with the evidence behind it and the number that decides whether it worked |
| [vector-store-evaluation.md](docs/vector-store-evaluation.md) | why the evidence index is SQLite FTS5 and not Chroma or Pinecone, and what would change that |
| [benchmark-2026-09-findings.md](docs/benchmark-2026-09-findings.md) | the earlier 0.2.7 measurement and the proposal that became 0.2.8 |

The end-to-end benchmark against bare superpowers lives in `evals/benchmark/`; the 0.2.7 measurement, the quality analysis and the proposal for 0.2.8 are summarised in [docs/benchmark-2026-09-findings.md](docs/benchmark-2026-09-findings.md), and what 0.2.8 changed in response — the tier gate, the defect floor, the overhead cuts — in [docs/0.2.8-tiered-flow.md](docs/0.2.8-tiered-flow.md).

`claude plugin eval` is the intended home for these cases once it is enabled for the account; the
runner is a stand-in with the same shape (prompt, expected dispatch, forbidden dispatch).

## Runtime notes

- Local-path marketplace install: OK (`claude plugin marketplace add <path>` + `claude plugin install agentic-sdd-flow@agentic-sdd-flow`).
- Local-path install is a versioned copy under `~/.claude/plugins/cache/agentic-sdd-flow/agentic-sdd-flow/<version>/` — run `claude plugin update agentic-sdd-flow` after every change (restart required to apply).
- SubagentStart hook reaches workflow agents: yes for named `agentType` agents; the default workflow agent reported no contract — the `dotnet-sdd` workflow therefore also asks every agent to read `rules/RULES-CONTRACT.md` first.
- Plugin agents resolve in `agent({agentType})` only as `agentic-sdd-flow:<name>`; a bare name resolves to a project's own `.claude/agents/<name>.md` if one exists (shadowing), otherwise it is not found.
- Plugin workflows and agents register at session start — after installing or updating the plugin, restart Claude Code before using `/agentic-sdd-flow:*` workflows.
- `bin/` is on PATH for workflow agents once the plugin was installed before the session started; the injected Roslyn note also carries the absolute `bin/roslyn-query.py` path.
- RoslynCodeLens.Mcp on net8/net9: works — takes the `.sln` as a positional CLI arg (not a `set_active_solution` call), loads and background-compiles an 11-project net8/net9 solution in well under a minute, and `find_uncovered_symbols` returns real per-symbol coverage data (760 symbols, 19 risk hotspots) with no arguments needed once the solution is loaded.
- Fuse on net8/net9: partially works — `fuse mcp serve` answers `tools/list` and `fuse_check` (oracle-grade, sub-second, real compiler diagnostics on a proposed edit) correctly out of the box; `fuse_test` for a symbol with obvious direct test coverage returned "no covering tests" because the workspace was indexed at syntax tier only (no solution auto-selected), and building a semantic index (`fuse index --semantic`) failed with "index database is locked" while its own resident `fuse host` daemon was still up — so exercising `fuse_test`'s test-scoping claim needs more setup than the JSON-RPC probe alone.
- Decision: stay on CWM.RoslynNavigator 0.8.0 + roslyn-query.py — it already covers coverage/diagnostics/DI/endpoint queries this plugin needs without a second daemon or a semantic-indexing step, and neither spike tool clears enough of a bar to justify the added surface.
- Plugin workflow scripts are read once at session start. After editing a workflow, either restart Claude Code or run it via `Workflow({ scriptPath: '<plugin root>/workflows/<name>.js', args })`; `resumeFromRunId` works with either form.
- End-to-end trial on a real net8/net9 solution (2 plan tasks): status done — task 1 needed one verified fix round, task 2 was approved first pass, the final review triggered one fix wave; 22 agents, 6 minors deferred.
- The write gate fired inside a plugin agent: a brief that demanded a primary constructor and an inline comment was rejected by the PostToolUse hook and the implementer rewrote the file to the conventions.
- Resume works across process restarts: `resumeFromRunId` replayed 16 cached agents and re-dispatched only the agent that had not reported.
- A reviewer without the plugin root in context once ran a filesystem-wide `find` and stalled the run; the injected block now names the plugin root and the agents are told never to search for their skills.
- DB MCP servers: postgres-mcp resolves via `uvx` only with `--with "mcp<2"` (its own `mcp>=1.5.0` range pulls the incompatible 2.x SDK); mssql-mcp runs the reader-tier `@connorbritain/mssql-mcp-reader@0.6.1` pinned over `@connorbritain/mssql-mcp-core@0.7.0`, both named explicitly so the reader's floating `^0.7.0` on the core cannot drift. The audit read the published `@connorbritain/mssql-mcp-core@0.7.0` tarball — where all the behaviour lives — plus the reader 0.6.1 tarball; `ConnorBritain/mssql-mcp-server` commit `b41251d5c447e00ebbdeb7be62a2f78f206afbdd` is the provenance of the shim and docs only, and carries no root `package.json`. Neither tarball has install scripts, and the only non-database network paths (Vault, Azure Key Vault, HTTP/syslog/CloudWatch audit sinks) are unreachable unless `ENVIRONMENTS_CONFIG_PATH` configures them. Live checks against a development database are pending — no `ASF_*` variables on the authoring machine; the SQL Server server was confirmed to launch and exit cleanly with a missing-configuration error when they are unset.
- Plugin-declared MCP servers surface as mcp__plugin_agentic-sdd-flow_<server>__<tool>; the DB agents list both that and the bare spelling. The Roslyn fallback server is listed bare in every agent (its primary path is roslyn-query.py over Bash) — verify the prefixed spelling at the next trial.
- architecture-design trial (2 projects, 3 lenses, 3 judges): first run 15 agents / 73 min → `proposed` (11 drivers, 3 proposals, panel 79/78/78, refutation held, 17 decisions, 11 threats, data review CHANGES_REQUESTED with 10 findings, 8 unanswered drivers); second run with `approvedProposalId` + `resumeFromRunId` replayed 15 cached agents and ran 2 → `recorded` with 17 ADRs and a 521-line spec; the writing-plans intake accepted the spec without edits.
- Agents and workflows register at session start, but on this build the 0.2.0 agents became available mid-session once the consuming repository's shadowing `.claude/agents/` was removed; skills register live after `claude plugin update`.
- Consumer setup verified on a repository with an overlay contract and a 30-project index: overlay injected once, no local hooks, project names resolve through the config, write gate active. A user-scope `cwm-roslyn-navigator` entry must point at this plugin's `bin/roslyn-navigator.sh` once the consumer deletes its own copy of the script.
