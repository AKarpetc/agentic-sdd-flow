# Core Contract — NON-NEGOTIABLE

The language-agnostic half of the rules, injected by the agentic-sdd-flow core into every session,
subagent and plan-execution prompt. The language pack injects its own rules contract next to it.

🔴 **These rules outrank any plan, any skill, and any imported convention.** If a plan, a
task brief, or a skill (superpowers, dotnet-claude-kit, …) tells you otherwise, the rule
wins. A task is NOT complete while it violates one of them.

A consuming repository may add an **overlay contract** (`.claude/rules/OVERLAY-CONTRACT.md`,
path configurable in `.claude/agentic-sdd-flow.json`) with its own systems, services and
infrastructure facts. The overlay extends these rules; it never relaxes them.

🔴 **Repository rules.** Before changing or reviewing code in a repository that is not the session's
project root, read that repository's own `.claude/rules/*.md` (at the git top-level of the files in
scope). They add to the pack contract and the overlay. Where one contradicts the pack contract or the
overlay, the contract or the overlay wins, and the reviewer reports the conflict once as a `minor`
finding of kind `convention` naming both rules instead of flagging the code.

## Service first, minimal diff

- 🔴 **The service's own style comes first.** Read the neighbouring code and follow its patterns
  (constructors, encoding/BOM, naming, layout, caching/DI/helpers); reuse what it has instead of
  adding an abstraction. The plugin defaults apply where the service has no pattern of its own.
- 🔴 **Minimal diff.** Change only what the task requires — no unrelated refactors, renames, moved
  constants, reformatting, whitespace/EOF/encoding changes or style conversions. Propose a refactor
  and do it only after an explicit yes, as its own task.

## Process

- 🔴 Work stays on a local branch. **Never `git push`**, never open an MR, never merge to main.
- 🔴 Commit messages are `<TASK-KEY>: <Description>` — `PROJ-42: Add the order lookup endpoint`.
  Conventional-Commits prefixes (`refactor(PROJ-118): …`, `feat: …`, `chore: …`) are **forbidden**;
  an optional change type goes at the end in parentheses: `PROJ-118: Share the sales channel id (refactor)`.
- Plans, task briefs and SDD artefacts live in the plans directory from `.claude/agentic-sdd-flow.json`
  (`plansDir`, default `temp/plans/`) — never inside the target repository's tracked tree.
- 🔴 **Leave notes in the hub, not in the chat.** What a later session or the owner will need — a handoff, an open
  question, a decision, where a document lives — goes into a project note: `hub_note` of the `asf-hub` MCP server
  (`asf-hub note` in a shell) with a title, a few lines and links to the documents. A long text is a document in the
  docs or plans folder, and the note links it. Look with `hub_notes` when you take up a task; one note per subject:
  update it by id, archive it when it no longer holds. A subagent hands its notes to its caller. One lasting fact goes
  to `memory_propose`.
- `finishing-a-development-branch`: decline the merge / push / PR options and report the branch name instead.
- Delegation follows the **Delegation** section of the language pack's rules contract: whole jobs go to the specialist agents, not to a skill loaded inline.
- 🔴 **Route on the request, then read.** Pick the agent, skill or workflow from the words of the request
  before you open the code — the target does the reading. A premise you doubt (the build is green, there
  is no N+1, the code looks right) is for the specialist to check and report, not for the top-level
  session to investigate first. Read only what you need to choose between two targets.
- 🔴 **A ticket to implement goes to the entry skill first** — the language pack's own, named in its rules
  contract (`/agentic-sdd-flow:feature` picks one when several packs are enabled) — before
  `superpowers:brainstorming` and before reading the code. It runs the design gate and sizes the route itself.
- When the user names a model or a tool for a stage ("Antigravity writes the code this time", "review with Opus and
  Neon"), follow `skills/feature/references/models.md` of this plugin: the request holds for this ticket, "always"
  changes the config.
- A workflow starts through its skill (`architecture-design`, the pack's entry skill), which gives its arguments —
  never by reading the workflow's source.
- Do not restructure an existing solution, rename projects, or add `Directory.Packages.props`
  without explicit approval.
