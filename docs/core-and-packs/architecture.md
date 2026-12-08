# Core and language packs — target architecture

The state after the core-and-packs change: one core, four language packs, project extensions, and the repositories that consume them. Status and next steps: [status.md](status.md). Russian: [architecture.ru.md](architecture.ru.md).

## Layers

```mermaid
flowchart TB
    subgraph MP["Marketplace: github.com/AKarpetc/agentic-sdd-flow"]
        CORE[agentic-sdd-flow — core]
        DN[asf-dotnet]
        TS[asf-typescript]
        SW[asf-swift]
        PY[asf-python]
    end
    subgraph R1["Repository A — .NET services"]
        A[settings.json]
        AX[.claude/ — own skills, agents, workflows]
    end
    subgraph R2["Repository B — iOS app"]
        B[settings.json]
        BX[.claude/ — own skills, agents]
    end
    subgraph R3["Repository C — several languages"]
        C[settings.json]
    end

    DN -- dependencies --> CORE
    TS -- dependencies --> CORE
    SW -- dependencies --> CORE
    PY -- dependencies --> CORE

    A -- enabledPlugins --> CORE
    A -- enabledPlugins --> DN
    B -- enabledPlugins --> CORE
    B -- enabledPlugins --> SW
    C -- enabledPlugins --> CORE
    C -- "enabledPlugins: all four packs" --> DN & TS & SW & PY

    CORE -- "extensions: roles, finalReview, onDone, testing, texts, contracts" --> AX
    CORE -- "extensions: testing, contracts" --> BX
```

| Layer | Decides | Lives in |
|---|---|---|
| Core | Orchestration: sizing, route, the `sdd` workflow, finding verification, resume, stop report | plugin `agentic-sdd-flow` |
| Language pack | Rules contract, write gate, code navigation, build / test / quality commands, risk globs, implement / review / gap-test agents | plugins `asf-dotnet`, `asf-typescript`, `asf-swift`, `asf-python` |
| Project extensions | A repository's own skills, agents, workflows and rules | the repository's `.claude/` or any enabled plugin; wired in only through `extensions` |
| Portable skills | Self-contained skills for other agents and skill marketplaces | `distribution.json` of the core and packs → `dist/skills/`; see [Portable skills](#portable-skills) |

- All five plugins live in this repository. Versions are git tags `<plugin>--v<semver>`; `dependencies` ranges resolve against them. One repository per pack was rejected: the manifest format and the core change together.
- One plugin with every language was rejected: the skill descriptions of every enabled plugin load into every session, so a .NET-only repository would carry TypeScript, Swift and Python skills.
- A repository enables the core and only the packs it needs. A pack pulls the core in through `dependencies`.
- Packs do not import core code at runtime: another plugin's install path is not a stable contract. The shared gate helper ("block only new violations") is copied into each pack by `scripts/sync-shared.py`; a test fails when the copies drift.
- A repository without .NET sees no skill with a .NET name: the core keeps no `agentic-sdd-flow:dotnet-*` stubs.
- No office skills (docx, pdf, xlsx): Anthropic's are under a proprietary licence and may not be redistributed. Install them from anthropics/skills.

### What each plugin ships

| Plugin | Contents |
|---|---|
| core | agents: fallback implementer and reviewer, findings-verifier, debugger, plan-reviewer, evidence-reconciler, design-*, docs-sync, migration-reviewer, postgres-specialist; skills: feature, quality-gates, architecture-design, spec-coding, html-docs, connect-extension, threat modelling, postgres, docker, ci-cd, lossless-doc-compress, mr-size, assertion-quality, test-gap-analysis; `workflows/sdd.js`, `architecture-design.js`; `bin/resolve.py`, `size.py`, `trace.py`; `rules/CORE-CONTRACT.md`; `schemas/agentic-sdd-flow.schema.json` |
| asf-dotnet | today's rules contract minus the sections that moved to the core (no rule text changes), `check-rules.py`, the context-pack gate, Roslyn `bin/`, the .NET agents and skills, aliases `dotnet-feature` and `dotnet-sdd` |
| asf-typescript, asf-swift, asf-python | `pack.json`, `rules/`, a gate script, `lspServers`, implementer / reviewer / tests-writer agents, language skills |

### Packs compared

| Pack | Write gate | Navigation | Tests | Coverage | Mutation | AC id in a test |
|---|---|---|---|---|---|---|
| asf-dotnet | check-rules.py | Roslyn | `dotnet test` | coverlet | Stryker.NET + CRAP < 10 | `[Trait("AC", "AC-3")]` |
| asf-typescript | eslint per file with a baseline; type errors from LSP diagnostics | typescript-language-server | vitest / jest; Playwright e2e | v8 / istanbul | Stryker-JS | test title `it("AC-3: …")` |
| asf-swift | swiftlint if configured, else `swift format lint` | sourcekit-lsp | `xcodebuild test` (XcodeGen) / `swift test` | xccov | Muter if installed, else `not run` | method name `test_AC3_…` |
| asf-python | ruff with a baseline; pyright diagnostics | pyright | pytest | pytest-cov + diff-cover | mutmut | `@pytest.mark.ac("AC-3")` or `test_ac3_…` |

`asf-swift` sets `maxParallel: 1`: parallel Xcode builds compete for the simulator and DerivedData.

The core workflows carry no language names. A pack's `workflowText` in `pack.json` supplies the language wording of their prompts — the review instruction, the context-pack sources, the test re-run hint, the navigation tools — and is baked into the pack's alias workflow (`asf-dotnet:dotnet-sdd`) or passed as `args.text`; without it the core uses neutral wording.

## One feature run

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer
    participant F as skill feature
    participant R as resolve.py
    participant Z as size.py
    participant W as workflow sdd
    participant P as pack agents
    participant C as core agents
    participant X as project extensions
    participant S as run-state.json
    Dev->>F: /agentic-sdd-flow:feature KEY description
    F->>R: Bash: resolve.py
    R-->>F: pack, roles, commands (JSON)
    F->>Z: Bash: size.py
    Z-->>F: signals, route, ambiguous
    F->>Dev: route in ≤ 10 lines, capped by maxAutoTier
    F->>W: Workflow agentic-sdd-flow:sdd (args)
    W->>P: TDD agent per task: red → green
    W->>P: pack reviewer
    W->>X: extraReviewers, in parallel
    W->>C: findings-verifier per finding
    W->>P: quality gates, then gapTests
    W-->>F: task statuses and commits, gates, acTrace
    F->>S: written on every return
    F->>Dev: stop report + onDone
```

| # | Step | Detail |
|---|---|---|
| 1 | Entry | `/agentic-sdd-flow:feature KEY <description> [--tier quick\|light\|mix\|standard\|deep] [--project <name>] [--resume]`. `/asf-dotnet:dotnet-feature` is an alias with `--pack dotnet`. |
| 2–3 | Resolve | Per role: repository config → pack manifest → generic core agent. Pack: any `detect` marker at the project root, else any `detectFallback` marker (asf-python: a folder holding only `*.py` scripts); priority dotnet > swift > python > typescript; a tie at the top stops the run. Manifest paths come from the `<asf-pack name version manifest>` tag each pack's SessionStart hook injects. Exit 2 on no pack, two packs or a missing agent — before any agent is dispatched. |
| 4–5 | Size | Signals from the plan's Files blocks matched against the pack's risk globs; the model is asked only when `ambiguous` is true, and only to pick between two neighbouring routes. |
| 6 | Propose | The route is capped by `routing.maxAutoTier`. |
| 7 | Dispatch | `quick` runs brainstorming → TDD in the session without the workflow. Every other route calls `sdd` with `{ project, projectDir, plan, spec, taskKey, mode, pack, roles, commands, resume }`; the workflow reads no files. |
| 8 | Implement | One agent writes the failing test, then the code. A test green before the change returns `needs_context`. Independent tasks run in waves, each in its own worktree from the wave head, integrated by cherry-pick in plan order. |
| 9–10 | Review | Pack reviewer plus `extraReviewers` in parallel; findings get prefixed ids (`R1`, `X1-1`) and are de-duplicated by file + line + issue. Light and mix review the whole branch, not each task. |
| 11 | Verify | Only real blocking findings reach a fix round: `maxFixRounds` 5, stall 2, debugger before a round after no progress. A fix starts with a failing test too. |
| 12 | Gates | The pack's `coverageDiff` and `mutationDiff` on `base..head`, budget `gateMinutes` (15); over budget reports `not run: budget`. Survivors and uncovered changed lines go to `gapTests`. |
| 13 | Final review | Whole-branch review; `trace.py` turns every acceptance criterion without a tagged test into an Important finding. |
| 14 | State | The skill writes `run-state.json` from the result; `--resume` skips approved tasks after checking their commits are ancestors of HEAD (matched by commit, then `git patch-id`, so a rebase survives and a squash is rejected). |
| 15 | Report | In the session only; no notifications outside it. `onDone` extensions are offered here. |

### Route sizing

| Signal | Route |
|---|---|
| ≤ 2 production files, no risk-glob hit | quick |
| 3–5 files in one project, or an internal entry point | mix |
| > 5 files, or a store schema (`risk.store`) | standard |
| `risk.contract`, a migration of existing rows, ≥ 2 projects, or `risk.infra` | deep |

The ladder is quick < light < mix < standard < deep; the cap compares by that order. `light` is forced only. `ambiguous` is true when a count is within 1 of a threshold or no paths are known.

## Project extensions

```mermaid
flowchart LR
    W[workflow sdd and skill feature] --> RO[roles / extraReviewers]
    W --> FR[finalReview]
    W --> OD[onDone]
    W --> TE[testing]
    W --> TX[texts]
    W --> CO[contracts]
    RO & FR & OD & TE & TX & CO --> N{"name"}
    N -- "no prefix" --> L[.claude/ of the repository]
    N -- "plugin:name" --> PL[an enabled plugin]
```

| Point | Called | Example: repository A (.NET services) | Example: repository B (iOS app) |
|---|---|---|---|
| `roles` | workflow roles; `extraReviewers` run next to the pack reviewer | `extraReviewers: []` | — |
| `finalReview` | instead of the final review, on request | `release-review` | — |
| `onDone` | offered in the report after `done` | `open-mr`, `deploy-preview` | — |
| `testing` | check on a test environment or a device | `env-testing` | `e2e` |
| `texts` | text that goes to people | `team-voice` | — |
| `contracts` | rule files added on top of the overlay | `.claude/rules/OVERLAY-CONTRACT.md` | `.claude/rules/OVERLAY-CONTRACT.md` |

Repository B after it enables the core and `asf-swift`:

```jsonc
// .claude/settings.json
"extraKnownMarketplaces": {
  "agentic-sdd-flow": { "source": { "source": "github", "repo": "AKarpetc/agentic-sdd-flow" } }
},
"enabledPlugins": {
  "agentic-sdd-flow@agentic-sdd-flow": true,
  "asf-swift@agentic-sdd-flow": true
}

// .claude/agentic-sdd-flow.json
"extensions": {
  "testing":   "e2e",
  "contracts": [".claude/rules/OVERLAY-CONTRACT.md"]
}
```

- A name without a prefix is an object from the repository's `.claude/`; `<plugin>:<name>` is an object of an enabled plugin. The type (skill, agent, workflow) comes from the file found.
- When the repository and a pack both ship a skill for the same job (build, run, debug, e2e, screenshots), `extensions` names the repository's one; the pack's stays reachable as `asf-swift:ios-*`.
- Repository facts — build targets, commit format, base branch — go into `extensions.contracts`, not into the pack contract.
- Skills with no extension point (release, signing, issue tracker) are not called by the core and work as before.
- `resolve.py --check` validates `extensions` against the schema and that every named object exists, naming the key and the closest match on a typo. The flow does not start on a config error.
- The `agentic-sdd-flow:connect-extension` skill, asked to "connect X", picks the point, writes the reference and runs the check.
- Hand-off keys (`review-environment`, `alerts`, …) map to skills or agents in `extensions.handoffs`; the old top-level `handoffs` key is read for one version with a warning.

## Portable skills

Part of the core's and packs' skills is exported as standalone folders in the [Agent Skills](https://agentskills.io) format and published for free on skill marketplaces, [Agensi](https://agensi.io) first. These skills install into Claude Code, Cursor, Copilot and other agents. Workflows, agents, hooks, MCP and `dependencies` work only in Claude Code and are not exported: the full flow stays in the plugins.

| Rule | Check |
|---|---|
| The folder is self-contained: `SKILL.md`, `scripts/`, `references/` | the export copies only the skill folder |
| Frontmatter: `name` ≤ 64 characters, `description` ≤ 1024, `license`, `metadata.version` | the Agent Skills validator |
| No `${CLAUDE_PLUGIN_ROOT}`, `agentic-sdd-flow:`, `asf-*:`, `mcp__` or Workflow calls | a test fails on a match |
| Subagents only where the agent supports them; otherwise the work runs in the session | review of the skill text |
| Own skills only; third-party ones (MIT, Apache-2.0) are not exported | licence and `THIRD_PARTY_NOTICES.md` |
| No private terms | the same denylist as the pre-push check |

- The export list is `distribution.json` at the root of the core and of each pack: name, version, price `free`.
- `scripts/export-skills.py` builds `dist/skills/<name>.zip` and runs the checks; a CI test checks every listed skill.
- Agents useful outside the flow (findings-verifier, plan-reviewer, evidence-reconciler) get a skill version; a test fails when the role text in the agent and the skill drifts.
- `sdd-lite` is a new core skill: spec → plan → TDD → review in one session without a workflow; it ends by pointing to the full plugin.
- First candidates: `spec-coding`, `mr-size`, `sdd-lite`, findings-verifier, plan-reviewer, evidence-reconciler; from `asf-dotnet`, `ssdt-reviewer`, `tests-writer` and `dotnet-code-review` without Roslyn. Authorship of each is checked before export.

## Release

| Phase | Ships | Gate |
|---|---|---|
| 1 | core 0.3.0 + asf-dotnet 0.3.0, behaviour of 0.2.12 | benchmark T1, T5, T6: same routes and scores (±1 acceptance check, cost ±15 %) |
| 1b | `distribution.json`, `export-skills.py`, the first free skills on Agensi | export checks green; each skill run in Claude Code and one other agent |
| 2 | core 0.4.0: TDD agent, resume, waves, `size.py`, EARS + trace, gates phase, stop report | T6 `standard` 10/10 at ≤ 2× the superpowers cost; T1 routed the same 3/3; a forced stop and resume replays no approved task |
| 3 | asf-typescript 0.1.0 | contract approved by the owner, gate advisory, two generic fixtures with hidden acceptance, one real task; then the gate blocks |
| 4 | asf-swift 0.1.0 | same |
| 5 | asf-python 0.1.0 | same |

Rollback: a consumer pins the previous marketplace ref in `.claude/settings.json` and reloads plugins. Phases ship separately, so a failed phase rolls back on its own.
