# Antigravity from the same sources

`.claude/` stays the only source of a project's skills, rules and subagents. `asf-hosts` builds what Antigravity
reads from it, and the core's PostToolUse hook rebuilds it after every edit under `.claude/{agents,skills,rules}/`
or of `.claude/agentic-sdd-flow.json`.

| Source | Antigravity reads | How |
|---|---|---|
| `.claude/skills/<name>/SKILL.md` | `.agents/skills.json` | a pointer to `.claude/skills` with `exclude`; no copies |
| `.claude/rules/*.md`, `overlayContract`, `extensions.contracts` | `.agents/rules/<name>.md` | relative symlinks |
| the core contract and the rules of the packs in `packRules` | `.agents/rules/asf-*.md` | generated copies: each rules contract always on, the full texts `model_decision` |
| `.claude/agents/*.md` | `~/.gemini/config/plugins/<plugin>/agents/` | converted: Antigravity tool names, `subagent: true`, `mainAgent: false`, no `model`, a description over 400 characters cut to its leading sentences — Antigravity drops the longest descriptions first when its budget runs out |

## Setup

```json
{
  "hosts": {
    "antigravity": {
      "skills": { "exclude": ["local-browser"] },
      "packRules": ["asf-dotnet"],
      "agents": { "plugin": "my-project-agents" }
    }
  }
}
```

| Key | Default | Meaning |
|---|---|---|
| `dir` | `.agents` | the customization root asf-hosts writes; Antigravity also reads the legacy `.agent/` and merges both |
| `skills.paths` | `[".claude/skills"]` | skill directories listed in `skills.json` |
| `skills.exclude` | `[]` | skills Antigravity must not load; skills with a broken frontmatter are left out as well |
| `packRules` | `[]` | packs whose rules are copied; the core contract comes with them |
| `agents.plugin` | none | the generated Antigravity plugin; without it subagents are not converted |
| `agents.source` | `.claude/agents` | where the subagents are |

Then `asf-hosts sync` (`plugins/agentic-sdd-flow/bin/asf-hosts`). `asf-hosts check` writes nothing and exits 1 on
drift or a problem. `sync` never replaces a file it did not generate: it names the file and stops. It removes
only outputs it wrote itself, recorded in `.agents/.asf-hosts.json`.

## Rules: one file for both hosts

Antigravity loads a rule only with `trigger` in its frontmatter, and cuts a rule at 24 000 bytes. Claude Code reads
only `paths` from a rule's frontmatter and ignores `trigger`, so one file serves both:

```markdown
---
trigger: always_on
---

# Overlay contract
```

`asf-hosts sync --fix` adds `trigger: always_on` to every rule without one. A rule over 22 000 bytes is an error:
split it into parts of up to 20 KB. Always-on rules share Antigravity's 20 000-token rules budget; over it, a rule
becomes a pointer the agent reads on demand. A rule needed only for some work can be `trigger: model_decision`
with a `description` — Antigravity then loads it when the work needs it, while Claude Code still loads it at start.

## Skills that work in both

Antigravity skips a skill whose `SKILL.md` has no YAML frontmatter or whose `description` is empty; `sync`
leaves such a skill out and reports it. A `name` that differs from the folder name breaks the Agent Skills spec and
gets a warning; agy 1.6.1 still loads it. A skill that calls the `Workflow` tool, an `mcp__` tool or
`${CLAUDE_PLUGIN_ROOT}` gets a warning unless its text says what to do in Antigravity, for example a
`## Antigravity` section: `call_mcp_tool` with `ServerName` and `ToolName`, paths relative to the skill folder.

## The plugin's own skills and subagents

`asf-hosts sync --global` shows Antigravity the plugin skills and subagents listed in
`~/.agentic-sdd-flow/antigravity.json`, for every workspace:

```json
{ "skills": ["postgres-best-practices", "docker"], "agents": ["docs-sync", "findings-verifier"],
  "userSkills": ["qr-code"] }
```

`userSkills` are skills from `~/.claude/skills`. Every `~/.claude/rules/*.md` — the personal rules Claude Code loads
in every project — is linked into the generated plugin's `rules/`, so a rule both hosts share lives in one file
there, with `trigger` in its frontmatter.

Skills are listed in `~/.gemini/config/skills.json` with `include_only`, pointing at the marketplace checkout of
the plugin (`~/.claude/plugins/marketplaces/agentic-sdd-flow/plugins/<plugin>/skills`), whose path survives
updates. Subagents are converted into `~/.gemini/config/plugins/agentic-sdd-flow/`. Skills, subagents, workflows
and MCP tools share Antigravity's customization budget, and items over it are dropped; list only what is used
there.
