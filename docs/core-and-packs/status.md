# Core and language packs — status

**2026-12-08: phase 2 and three new language packs released as the core 0.4.0, asf-dotnet 0.4.0 and asf-typescript, asf-swift, asf-python 0.1.0.** 2026-12-07: phase 1 done and measured: the core 0.3.2 and asf-dotnet 0.3.1 pass the benchmark gate against 0.2.12 run on the same day, and the routing eval passes 15/15. Russian: [status.ru.md](status.ru.md). Target architecture: [architecture.md](architecture.md).

## Decided

- Three layers:
  - **core** (`agentic-sdd-flow`): orchestration, roles, resume, stop report;
  - **language packs**: `asf-dotnet`, `asf-typescript`, `asf-swift`, `asf-python`;
  - **project extensions**: skills, agents and workflows from a consumer repository's `.claude/` or any enabled plugin, wired in through `extensions` in `.claude/agentic-sdd-flow.json`.
- One public repository, one marketplace, several plugins. Each pack depends on the core.
- `asf-dotnet` keeps today's rules contract unchanged.
- Nothing specific to an employer, client or private project goes into this repository. A pre-push check against a denylist kept outside the repository enforces it.
- Public docs come in pairs: `<name>.md` (English) and `<name>.ru.md` (Russian).
- Workflow changes:
  - TDD in one agent per task;
  - resume from a saved run state;
  - parallel waves of independent tasks in worktrees;
  - deterministic sizing;
  - EARS acceptance criteria traced to tests;
  - a quality-gates phase;
  - a stop report in the session only.
- `html-docs` moves into the core. The core also ships the `connect-extension` skill.
- Portable skills: own self-contained skills are exported in the Agent Skills format and published for free, Agensi first ([architecture](architecture.md#portable-skills)).
- 2026-12-05: the docx, pdf and xlsx skills were removed — Anthropic's licence forbids redistributing them.

## Done (2026-12-05)

- Phase 1 & 1b plan written: [plan-phase-1.md](plan-phase-1.md).
- Private-terms pre-push check: `scripts/check-private-terms.py`, `scripts/install-git-hooks.sh`, unit tests.
- Config schema (`schemas/agentic-sdd-flow.schema.json`) and `extensions` support in `scripts/asf_config.py` (with `handoffs` deprecation warning).
- Pack/role/extension resolver `bin/resolve.py` (`--check` with nearest-name suggestions, exit 2 on missing/ambiguous pack or missing role).
- Shared gate helper `shared/gate_baseline.py` and `scripts/sync-shared.py` drift check.
- `skills/connect-extension/SKILL.md`.
- Portable skills export: `distribution.json` and `scripts/export-skills.py` (Agent Skills validation, plugin-coupling & third-party checks, zip export).

## Done (2026-12-07)

- `html-docs` in the core (`skills/html-docs/`): no private terms, the docs root comes from `HTML_DOCS_ROOT` or `docs` under the cwd, scripts run from `${CLAUDE_PLUGIN_ROOT}`.
- Spikes on Claude Code 2.1.332, two throwaway plugins:
  - a workflow of plugin A dispatches `B:<agent>` with a schema and gets its result;
  - a pack's SessionStart and SubagentStart hooks inject `<asf-pack … manifest="${CLAUDE_PLUGIN_ROOT}/pack.json"/>` with the path expanded; the main session, an `Agent` subagent and a workflow agent all see it;
  - `"dependencies": ["<core>"]` in the pack's `plugin.json`: installing the pack from a marketplace installs the core too.
- Task 8, physical split: `plugins/agentic-sdd-flow` (core) and `plugins/asf-dotnet` (pack, `dependencies` on the core, `pack.json`); the 0.2.12 contract split into `CORE-CONTRACT.md` and the pack's `RULES-CONTRACT.md` with a test that keeps every line once; `sdd.js` takes `args.roles`, `asf-dotnet:dotnet-sdd` is generated from it by `scripts/sync-shared.py`; the core `feature` skill resolves the pack and hands over to `dotnet-feature`; Roslyn MCP in the pack, database MCP in the core.
- LSP spike: `lspServers` in a plugin gives the model the `LSP` tool for TypeScript, Python and Swift. Cross-file references do not work out of the box (TypeScript does not find `tsserver`, pyright returns only the definition, sourcekit-lsp returns nothing); each pack has to configure its server.

## Phase 1 gate (2026-12-07)

0.2.12 was run from a checkout (`run.py --plugin-dir … --entry /agentic-sdd-flow:dotnet-feature`) on the same machine and day, because the environment moved since September: an empty session now carries about 68k tokens of context, the same on both versions.

| Task | 0.2.12 | 0.3.x | Cost |
|---|---|---|---|
| T1 | quick, 4/4, $3.83 | quick, 4/4, $5.05 / $4.09 / $3.25 | +8 % (mean of three) |
| T5 | quick, 5/5, $2.71 | quick, 5/5, $3.15 | +16 % (one sample each) |
| T6 | mix, 10/10, $19.45 | mix, 10/10, $18.33 | −6 % |

Routes and acceptance are equal in every cell, the planted bug is fixed everywhere and no run adds a convention violation; the three cells together cost −1.5 %. The first T6 run on 0.3.1 found a split bug: `sdd.js` read `meta.name`, which the Workflow runtime does not expose, so every run crashed at its final log line. Fixed in 0.3.2 with a test.

Routing eval: 9/15 on 0.3.1, and 0.2.12 failed the same six cases on the same day — the model now checks the brief's premise in the top-level session and runs out of turns before it dispatches. The core contract now routes on the request before reading the code, sends a ticket to the pack's entry skill before brainstorming, and starts a workflow through its skill; `dotnet-feature` caps the sizing look at two tool calls. Three cases were fixed where the fixture contradicted the brief or the budget could not fit the correct route. Result on the installed 0.3.2: 15/15.

Also in 0.3.2: hand-off keys live in `extensions.handoffs` (a top-level `handoffs` is moved there with a warning); the core workflows carry no language wording — the pack's `workflowText` supplies it, and the .NET alias prompts stay unchanged.

## Done (2026-12-07, after the gate) — core 0.3.3, asf-dotnet 0.3.2, released from main

- Extension points are called: `extraReviewers` review next to the pack reviewer in every review phase, with `X<n>-` ids, merged duplicates and the same verifier; `contracts` files ride along with the overlay; the core lists the configured points in a `<project-extensions>` block, and the entry skill passes `extraReviewers` to the workflow, writes text for people through `texts` and offers `testing`, `finalReview` and `onDone` in its report. A Node harness runs the workflows under a stubbed runtime in the unit tests.
- [docs/extensions.md](../extensions.md) and [extensions.ru.md](../extensions.ru.md). Asked to connect a skill to testing, the agent picks `testing` through `connect-extension` and writes a config that passes `resolve.py --check`.
- `html-docs`: the page language comes from the `.en.md` / `.ru.md` suffix or `docsLang` (default `ru`), and a language pair links both ways.
- The pre-push check scans the added lines, messages and authors of the commits being pushed.

## Done (2026-12-08) — core 0.4.0, asf-dotnet 0.4.0, asf-typescript, asf-swift, asf-python 0.1.0

Phase 2, in the core `sdd` workflow and the entry skills:

- **TDD task agent.** One agent per task writes the failing test, reports the red run, writes the code and reports the green run; a task never seen green ends `unstable`. A code task gets no separate tests agent; the new `gapTests` role (repository, pack, then the tests role, then the core `implementer`) writes the tests the gates ask for.
- **Run state and resume.** After every workflow return the entry skill writes `run-state.json`; an answer or `--resume` starts a fresh run that skips approved tasks whose commits are still on the branch and applies a stopped task's patch first.
- **Waves.** A plan of six tasks or more runs independent tasks in parallel waves, each in its own worktree, landed by cherry-pick in plan order; a smaller plan runs one task at a time in the main checkout. `args.waves` forces or forbids waves.
- **Sizing.** `bin/size.py` picks `quick`, `mix`, `standard` or `deep` from the planned files, the projects and the pack's risk globs; the model decides only between two candidates when the script returns `ambiguous`.
- **Acceptance criteria.** Specs list `AC-n` criteria in EARS form, plan tasks name them on an `AC:` line, tests carry the ids the pack's way, and `bin/trace.py` lists the criteria no plan task or tagged test covers.
- **Quality gates.** Diff coverage and mutation run on the branch diff before the final review; surviving mutants and uncovered changed lines get one `gapTests` wave and a rerun on those files, and what stays open goes to the final review.
- **Stop report.** One report in the session: route, status, branch, commit range, tasks, gates, and every pending decision with the exact answer that resumes the run.
- **Extension points.** A pack declares risk and test globs, the AC tag, parallelism and the gate commands in `pack.json`; a repository sets `maxParallel`, `gateMinutes` and its own `gapTests` agent; `bin/resolve.py` prints the ready workflow args.
- **Cost tuning.** In `standard`, a small green task with tagged tests and no risky path skips the per-task review, and the final review gets its brief to review it in full; analyze, integrate, the gates, the final re-review and narrow verifications run on Sonnet (`args.models` overrides).

Language packs 0.1.0, each with a rules contract, a language server, reviewer and tests-writer agents, an entry skill, an `sdd` alias and benchmark fixtures; their write gates are advisory — they report the violations an edit adds and do not reject the write:

- `asf-typescript`: TypeScript and JavaScript — Workers, React and Forge; ESLint gate; typescript-language-server.
- `asf-swift`: XcodeGen iOS apps and SwiftPM packages; `swiftc -parse` and lint gate; sourcekit-lsp; the `ios-build`, `ios-run`, `ios-debug`, `ios-e2e` and `ios-screenshots` skills.
- `asf-python`: packages, CLIs and bare scripts; ruff gate; pyright.

### Phase 2 gate (2026-12-08)

Measured on the same machine on the same day.

| Task | Run | Acceptance | Cost / time |
|---|---|---|---|
| T6 | `standard`, before tuning | 10/10 | $18.65 / 35 min |
| T6 | `standard`, after tuning round 1 | 10/10 | $10.98 / 23.5 min |
| T6 | `standard`, after tuning round 2 | 10/10 | $10.23 / 24 min |
| T6 | superpowers baseline | 10/10 | $2.46 / 6 min |
| T1 | routed `mix`, three runs | 4/4 each | $4.50 / $3.84 / $4.05 |

T1 routed `mix` on all three runs. The cost gate "`standard` ≤ 2× superpowers" was not met. The owner released with the gate restated as "`standard` costs no more than `mix` of 0.3.x ($18.33) at equal acceptance", which T6 meets.

Known gaps:

- The Swift fixtures do not run simulator UI tests.
- Muter and mutmut were not installed, so the Swift and Python mutation gates report `not run`.
- sourcekit-lsp `findReferences` returned nothing before the project was indexed.

## Done (2026-12-08, after the release) — core 0.4.1, asf-python 0.1.1

- Pack detection also matches markers one level down (`*/__init__.py`), so a Python project whose package sits in a subfolder resolves to `asf-python`.

## Done (2026-12-08, later) — core 0.4.2, asf-dotnet 0.4.1, asf-typescript 0.1.1, asf-swift 0.1.1, asf-python 0.1.2

- Agents that change or review code read the target repository's own `.claude/rules/*.md` when it is not the session's project root. The core contract states the precedence: the pack contract and the overlay win a conflict, which the reviewer reports once as a minor `convention` finding. The sdd context pack lists the files under "Repository rules", and the implementer, task, final and plan reviewer prompts point at them; the dotnet review's deep pass applies the rules its checklist lacks.

## Done (2026-12-18) — core 0.5.0

- Per-agent usage metering: on `SubagentStop` the core appends each subagent's tokens per model and their cost to `~/.agentic-sdd-flow/usage/<session>.jsonl`, priced from `pricing.json`. `bin/usage-report.py` summarises a session or an sdd run; the stop report carries its `Usage:` line, and the benchmark report shows agent usage and cache share per cell. Only subagents are counted; Antigravity and Codex runs are not measured yet.

## Done (2026-12-19) — core 0.6.0

- Session hub and orchestrator: `bin/asf-hub` (CLI), the `asf-hub` MCP server and a local page on 127.0.0.1 share one SQLite hub of sessions, messages, locks and worker runs under `~/.agentic-sdd-flow/hub/`. `asf-hub dispatch` starts Claude Code (`claude -p --permission-mode auto`) and Antigravity (`agy acp`, behind a gate that makes it ask the owner before a push, merge, deploy or publish — in Telegram with buttons and in the launching session) workers in git worktrees under a detached supervisor; `wait`, `team`, `tell` and `stop` steer them; `import` copies another hub database. The `orchestrate` skill runs several tickets through such workers from one session; the `orchestration` block of the project config sets tools, models, worktree root, branch pattern and the brief/report folder.

## Done (2026-12-26) — core 0.18.0, asf-dotnet 0.5.6, asf-typescript/asf-swift/asf-python 0.2.6

Who works by the size of the change: `sizes` in the `models` block names sizes of the project's own, `bySize` of a stage says who works on each. A finished change is measured over the whole repository since its branch point ([models.md](../models.md#by-the-size-of-the-change)).

The Telegram bot tries a connection that breaks while it is made again at once, and its log carries the time.

## Done (2026-12-26) — core 0.17.0

Night runs: `asf-hub schedule` starts a task at its time as a worker of the owner; a launchd timer ticks every minute, a wake alarm set through a narrow `sudoers` rule wakes a sleeping Mac, a run that could not start leaves a note with the reason. The `night-run` skill writes the task ([night-runs.md](../night-runs.md)).

## Done (2026-12-26) — core 0.16.0, asf-console 0.3.2, asf-dotnet 0.5.5, asf-typescript/asf-swift/asf-python 0.2.5

The task file: with the `taskContext` block a session keeps `<dir>/<KEY>.md` — done, decided, ruled out, next — and a hook brings it back after a compaction and into a new session of the task ([task-context.md](../task-context.md)). The packs carry only the shared config reader.

Project notes: a session leaves what later ones will need in the hub with `hub_note`, links included; a new session of the project starts with the list, the owner reads them on the pages, in the CLI and in Telegram ([orchestrate.md](../orchestrate.md#notes)).

## Done (2026-12-25) — core 0.15.1, asf-console 0.3.1, asf-dotnet 0.5.4, asf-typescript/asf-swift/asf-python 0.2.4

- The Telegram bot writes only when the owner is asked something: a `question` or `request` to `owner`, a question a session has kept open for 5 minutes, a worker's permission request ([orchestrate.md](../orchestrate.md)).
- `bin/session-report.py` counts a period of work from Claude Code's transcripts and compares it with a saved one.
- An `sdd` run stops when no configured model reviews a task, and a writer that asks for a stronger model gets the next one of the stage.
- `models.py` and `asf-hosts` work on the project named by `--project-dir`, whatever project the session runs in.
- `asf-console` finds workers launched by hand on other machines under the names `team` prints, hears a hub that was made anew there and keeps `--base` for projects this machine has no clone of.
- **Upgrade note:** restart open sessions after the update: until then the bot does not hear of the questions open in them.

## Done (2026-12-24, late night) — core 0.15.0, asf-console 0.3.0, asf-dotnet 0.5.3, asf-typescript/asf-swift/asf-python 0.2.3

- Models by stage: the `models` block says who plans, writes and reviews, with `and`/`or`, `escalateAfter`, `risky` and the project's own `reviewers`; a request in the conversation wins for that ticket, quotas are remembered and whoever did not take part is named ([models.md](../models.md)). The comparison with one model for everything is still to be measured.
- `placement` in `hosts.json` says which machines a project may run on; clones are found by the address of their origin and can be made with `asf-console projects clone` ([console.md](../console.md)).

## Done (2026-12-24, night) — core 0.14.0, asf-console 0.2.0

Workers on other machines: any number of them in `hosts.json`, each with its own hub, reached over one ssh connection. The page and new commands (`dispatch`, `tell`, `stop`, `collect`, `team`, `hosts check`) work with all of them; the home hub holds the ticket, carries the mail both ways and receives the branch and the report on `done`. The `orchestrate` skill says when to use them ([console.md](../console.md)).

## Done (2026-12-24, later) — core 0.13.0, asf-console 0.1.0

A new plugin, `asf-console`: a local page over the session hub with every worker it launched, their conversations and the owner's actions — answer, interrupt, stop, allow or deny, launch. `asf-console install` keeps it running on macOS; [console.md](../console.md) describes it.

- A Claude worker's conversation is read from Claude Code's own transcript, which has the times and every run of it; an Antigravity worker's from its run log.
- Everything is done as `owner` with a permanent token that only the page's own address holds; the service listens on `127.0.0.1` only.
- A worker has one live run: `dispatch` and `tell` refuse a second one in the transaction that records it, and a message to a worker that is still starting reaches that run.
- The page shows this machine. Workers of other machines over ssh are the next step.

## Done (2026-12-24) — core 0.12.0, asf-dotnet 0.5.2, asf-typescript, asf-swift, asf-python 0.2.2

Memory, part 2:

- Only the owner's word verifies a record: `add --as owner`, `memory verify <id> --as owner` or an import. A session starts with verified records only; `memory_recall` shows every record and marks the rest `unverified`. Agents, the consolidator and ageing leave alone what the owner added, verified or imported.
- Every verifier verdict of an `sdd` run, real or noise, becomes a memory candidate with the reviewer's role, and Analyze puts up to 8 records into the context pack's **Memory** section.
- Environment traps: a record with a trigger, `cmd:<words>` or `path:<glob>`, is shown right before a matching command or edit, once per session. Without any trap the hook takes about 40 ms and runs no git.
- `asf-hub memory import-claude` brings in Claude Code's auto-memory as one undoable operation; `memory keywords` adds Russian and English search words. Measured on 243 notes and 40 queries: recall@8 1.00 in the note's language, 0.90 across languages (0.60 without keywords), so no vector index.
- A proposal needs a reason, and text that speaks to the agent instead of stating a fact is refused. Agent records unused for 365 days (episodic: 180) are archived, undoably. An undone operation no longer blocks undoing earlier ones.
- `asf-hosts sync --global` gives every Antigravity session the `asf-hub` server, and with it the memory.

The repository part of an `sdd` context pack is cached by commit in `~/.agentic-sdd-flow/maps/` and rebuilt only where its source files changed. A worker's stopped relay reaches the orchestrator at once, as an alert.

- **Upgrade note:** the first 0.12.0 session moves the memory to schema 2, and an older plugin cannot open it afterwards: update every install on the machine, then restart running sessions, orchestrators and bots. Hub schema stays 4. Records stored before the upgrade count as verified (`migrated`).

## Done (2026-12-22) — core 0.11.3

- A worker starts only when the machine has room for it: `dispatch`, `tell` that resumes a finished worker and the relay successor check free memory, load and the live-worker limit over the whole hub, counting workers younger than `warmup` at their full estimate; a refusal exits 4 with every number, `--ignore-resources` overrides it. `asf-hub capacity` prints the same numbers, and the orchestrate skill asks the owner when fewer workers fit than keys.
- The supervisor's guard pauses the youngest running worker (`SIGSTOP` to its process tree) when free memory falls below `pauseBelow` and continues it at `resumeAbove` or when no other worker runs, one action per `guardCooldown` on the machine; the orchestrator gets an `alert` and an `event`. Supervisors run at `nice` 10 and workers get `MSBUILDDISABLENODEREUSE=1`. Settings: `orchestration.resources`; `ASF_HUB_RESOURCES=off` turns it all off. Live: the guard stopped and continued a real process tree; `capacity` on a 36 GB / 14-core laptop with three workers and load 40 answers 0.
- **Upgrade note:** hub schema stays 4, memory schema 1; restart running orchestrators so their supervisors and `dispatch` come from 0.11.3.

## Done (2026-12-22) — core 0.11.2

- A worker that exits without `done` (or never starts) reaches its orchestrator at once: an `alert` from `asf-hub` in `steer` mode, delivered at its next tool call; the worker is `blocked` before it goes out. A stop, a handoff, a stopped relay and an exit after `done` stay `event`s for the wake after the turn. The bot reports session states, not message kinds, so Telegram gets nothing new.
- Antigravity permission requests asked in parallel are answered as each is decided: the supervisor keeps them in one table and one waiting loop; the turn's end, the worker's exit, the deadline and any error close every open request; after a decision the worker stays `blocked` on its run's next open request.
- Antigravity side effects: agy reports no result after a call, so its writes are recorded `unconfirmed`. A repeated `glab mr create` / `gh pr create` with a known branch checks the forge (`glab mr list --source-branch --all`, `gh pr list --head --state all`, with the call's `-R`): an open MR is refused as done, none or only closed ones let the call run, only merged ones, a failed check, a fork head and every other repeated write go to the owner through the gate with the receipt. A failed or denied call keeps an earlier receipt; `-R=x` and `-s=x` are read; the gate hook waits up to 20 s. Live: an agy worker whose first `glab mr create` failed retried it and reached done.
- **Upgrade note:** hub schema stays 4, memory schema 1; `unconfirmed` is a new value of the effects state, which an older plugin treats as no receipt.

## Done (2026-12-22) — core 0.11.1

- Claude worker relay works: the session-state hook marked every `claude -p` worker done when its process ended, so the supervisor took an interrupted worker for a finished one and never handed over. A dispatched worker (`ASF_HUB_WORKER=1`) now reports done itself, and only a new start or prompt moves a session out of done. Live on Sonnet 5.5: a Claude ticket ran 4 links and 3 handoffs to done (37 tests green), an Antigravity ticket 2 links to done, the no-progress guard stopped a chain whose links could not commit.
- Hub identity and authority: a hub session acts only under its own name in MCP and the CLI (`ASF_HUB_SESSION`), never joins as `human`, and cannot post as `asf-hub`; only the owner, a human session or the run's orchestrator answers a permission request or instructs a worker; a one-off yes picks a one-off option.
- Antigravity gate: the patterns live beside the `--add-dir` folder (`<project>.ask.json`) and the hook file is rewritten at every launch; any call that names the hub, memory, gate or bot settings folders asks the owner; more commands ask — `gh`/`glab` `release` and writing `api` calls, comments and notes, `twine upload`, `uv publish`, `docker`/`podman` `push`, `asf-hub permit|stop|tell`, quoted or joined option values; a pattern that does not compile falls back to the defaults.
- Relay: `.env` files stay out of the WIP commit and the index; the relay interrupt is cleared before the handoff turn; the successor keeps the branch; a new Done line is progress, a supervisor-written handoff is not; the window is found behind subagent lines; an ACP turn and its permission requests end at the turn's deadline and the agent's process group is ended.
- Memory: trigram index follows the SQLite build; `MemoryStoreError` replaces a name that shadowed the builtin; secrets are kept out of every journal reason; `consolidate.log` rotates at 1 MB; consolidate creates no database; an update keeps its record's scope.
- Also: Telegram text is scrubbed of credentials; workers get no `ASF_BOT_*` settings; steer messages behind an interrupt reach the next prompt; the wake watcher restores SIGTERM; `asf-hub dispatch --project-dir`.
- **Upgrade note:** a shell or MCP server with `ASF_HUB_SESSION` acts only as that session. The Telegram owner chat must be the private chat with the bot: buttons are answered only from it. Hub schema stays 4, memory schema 1.

## Done (2026-12-22) — core 0.11.0

- Context relay: a Claude Code or Antigravity worker the orchestrator launched hands its work to a fresh successor when its window fills. The supervisor reads the fill from the log (Claude: the last answer's input with cache against `relay.window` by model, default 1 000 000, `haiku` 200 000; Antigravity: `usage_update.used/size`), ends the turn at `relay.at` (default 0.7) at a safe point, runs a handoff turn in the same conversation (`handoff-N.md`), commits what is left as `<KEY>: WIP handoff N` (the ticket folder left out) and starts the successor under the same name with `brief-r<N+1>.md` and memory. Live: an 8-note ticket ran through 4 Claude links and 3 Antigravity links to done without the owner.
- Guards: no relay for a worker that finished; `stop` reaches the handoff turn; a handoff turn outliving its timeout is killed; the worker's own handoff is kept; no progress between two handoffs, `relay.max` (5) links or a successor that cannot start → `blocked` with `relay stopped: …`.
- **Upgrade note:** relay is on for every project with an `orchestration` block; `"relay": {"at": 0}` turns it off. The hub may now interrupt a worker under the reserved name `asf-hub`. Hub schema stays 4.

## Done (2026-12-21) — core 0.10.0

- One memory for every agent (part 1 of the 1.0 memory): `memory.db` in `~/.agentic-sdd-flow/memory/` (SQLite, word and word-part search, so Russian forms match), scoped to a repository by its `origin` name and root commit or to the user. A Claude Code session starts with up to 8 facts of its repository; `memory_recall`, `memory_propose`, `memory_forget` in the `asf-hub` MCP server reach Antigravity workers too; `asf-hub memory recall|add|list|show|forget|consolidate|ops|undo|context`.
- Agents only propose; a consolidator runs after a Claude session and after every worker run, one Haiku call per 20 candidates, and the code enforces the rules: targets only among the records shown and still active, each record changed once per pass, the owner's records untouched, at most a quarter of an area archived per pass, no re-add within 14 days, a candidate undecided 5 times dropped. Every operation is journalled; `undo` refuses when a later operation changed the records unless `--force`.
- A fact with a token, a key, a JWT, credentials in a URL or a `*_TOKEN=`/`*PASSWORD=` assignment is refused and stored nowhere. The `orchestrate` skill fills a brief's `Memory` from recall and proposes what workers report to remember.
- Hub schema stays 4; the memory has its own schema 1.

## Done (2026-12-21) — core 0.9.0

- The orchestrator opens with a `status` turn, so the hub can wake it before the owner writes; it answers a session's question about the hub's state in one line and relays any other question to the owner word for word.
- A `SessionStart` hook (`tool-path.py`) puts `~/.gemini/bin` on every session's Bash `PATH` when `agy` is installed there, so a session no longer reports Antigravity missing; `dispatch` finds the same folder.
- Review fixes from 0.8.2–0.8.4: the gate asks about a tool joining a read verb to a write one (`get_and_delete_branch`); a `glab`/`gh` write that exits 0 without a link stays "outcome unknown"; transcript lines without ids are separate messages; wake-watcher claims are serialised and a missing hub is not created; an interrupt is shown again on the next prompt and never restarts the ended turn; the bot polls every 3 s while a worker runs, sends requests without a project, ignores stickers while locked and answers strangers' buttons; the agy supervisor survives malformed params and a busy hub.
- Hub schema stays 4: no restart is needed for the schema.

## Done (2026-12-21) — core 0.8.4

- One event model for worker logs: `asf_hub/events.py` reads Claude Code transcripts, `claude -p` logs and Antigravity ACP logs into `prompt`, `message`, `command`, `edit`, `read`, `tool`, `subagent`, `permission`, `usage`, `result`; `asf-hub events`, `team` shows the last action and tokens, the supervisor records `runs.usage` (`input`, `output`, `cacheRead`, `cacheWrite`) for both tools.
- Side-effect receipts: in a hub session a repeated MR (keyed by project remote and source branch), comment or other write is refused by the `hub-effects.py` hook (Claude) and the gate (Antigravity); an unfinished one is "outcome unknown" for 15 min, a repeated comment is allowed after 24 h; `asf-hub effects`, `asf-hub effect resolve` (orchestrator or owner only).
- Hub schema 4 (`effects`): sessions and bots on an older plugin report "update the plugin" until updated and restarted.

## Done (2026-12-21) — core 0.8.3

- Delivery into a running session: the `hub-deliver.py` hook hands a hub session (`ASF_HUB_SESSION`) its personal `question`, `request`, `done` and `alert` messages — `steer` at the next tool call, `queue` with the next prompt or at `Stop`, `interrupt` (human senders only) ends the turn. `asf-hub tell` steers a running worker, `tell --now` and the bot's `/now` interrupt it.
- Wake-up: the bot's orchestrator runs with `ASF_HUB_WAKE=1`; the `hub-wake.py` `Stop` hook (`asyncRewake`) waits on the hub without a model while it idles and wakes it on a personal `question`, `request`, `done`, `alert` or `event`. Workers and the owner's sessions are never woken.
- Read receipts: `reads.at`, `asf-hub receipt <id>`, and `asf-hub team` shows whether a worker has read its last instruction.
- Hub schema 3 (`messages.mode`, `reads.at`): sessions and bots on an older plugin report "update the plugin" until updated and restarted.

## Done (2026-12-21) — core 0.8.2

- Antigravity workers run over `agy acp`: the supervisor drives the session in `auto` mode, puts the current step in the hub status and the token usage on the run (`runs.usage`), and resumes a finished worker with `session/load`.
- The gate (`scripts/agy-gate.py`, a `PreToolUse` hook loaded with `--add-dir`) makes agy ask before a push, merge, MR/PR create or merge, deploy, package publish or a writing MCP tool; `orchestration.tools.antigravity.ask` replaces the patterns. A request is never refused on its own: it goes to Telegram with Allow and Deny buttons and to the launching session (`hub_permit`, `asf-hub permit`, `asf-hub permits`); the first answer wins, a request of a dead worker becomes `gone`.
- The hub bot takes its password as a plain message, needs none without `ASF_BOT_PASSWORD`, runs an action sent while locked once the password follows within 10 minutes, and keeps polling past a failed Telegram call.
- Hub schema 2 (`runs.usage`, `permissions`): sessions and bots on an older plugin report "update the plugin" until updated and restarted.

## Done (2026-12-21) — core 0.8.1

- `asf-hub bot chats` finds the chat id with only the token set; a bad bot setting prints one error line. The launchd agent from `asf-hub bot install` runs the marketplace checkout, whose path survives plugin updates.

## Done (2026-12-21) — core 0.8.0, asf-dotnet 0.5.1, asf-typescript/asf-swift/asf-python 0.2.1

- Session state: the core's `session-state.py` hook records each session's state in the hub (`working`, `blocked`, `waiting`, `idle`, `done`) from eight Claude Code events; `orchestration.trackSessions` records sessions outside `dispatch`.
- `asf-hub brief` and the `hub_brief` MCP tool: who needs the owner and why, who works or went silent, failed runs and locks in a few lines.
- Antigravity from the same sources: `bin/asf-hosts sync|check [--global] [--fix]` builds `.agents/skills.json`, rule symlinks, pack rules and a subagent plugin from `.claude/`; a PostToolUse hook resyncs after edits; `hosts.antigravity` in the config ([docs/hosts.md](../hosts.md)).
- `asf-hub bot`: a Telegram bot without a model (`/status`, guarded `/orch`, `/tell`, `/stop`, state notifications) and the Haiku orchestrator profile `/orch` starts with Remote Control.
- Packs: the shared `asf_config.py` copy knows `trackSessions`.

## Done (2026-12-19) — core 0.7.0, asf-dotnet 0.5.0, asf-typescript/asf-swift/asf-python 0.2.0

- Context diet: the entry skills write an active-pack mark (`bin/resolve.py --mark-active/--clear-active`, `.superpowers/sdd/active-pack.json` in the main checkout); a pack's SubagentStart hook inserts its contract only into agents of a run that names it, and without a fresh mark behaves as before. At session start each pack prints a short pointer; its PreToolUse hook inserts the full contract once per session on the first write to a matching file or the entry-skill call. `extensions.contracts` entries may carry path globs and are inserted only when the run's files match. With four packs enabled, a .NET run's subagent gets 16.4 KB of hook insertions instead of 43.4 KB and a session starts with 6.6 KB instead of 35.9 KB.

## Next

1. Trial tasks for each new pack on real projects, then switch the pack gates from advisory to blocking.
2. Publish the first free portable skills on Agensi (phase 1b).
