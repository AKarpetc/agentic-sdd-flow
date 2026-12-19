#!/usr/bin/env python3
"""Injects the asf-dotnet pack tag and the .NET rules contract.

Modes:
  session   SessionStart hook  — prints the pack tag and a pointer to the contract (the contract itself when
            a fresh active-pack mark names this pack).
  subagent  SubagentStart hook — emits JSON additionalContext for every dispatched agent.
  prompt    UserPromptSubmit   — prints the contract when the prompt starts a plan-driven flow.
  pretool   PreToolUse         — the session block once per session, on the first write to a .NET file
            or a call of the entry skill.

The core injects its own contract, the overlay and the routing policy next to this block.
"""

import json
import os
import re
import subprocess
import sys

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))
import active_pack  # noqa: E402
import agent_scope  # noqa: E402
import pack_pointer  # noqa: E402
MANIFEST = os.path.join(PLUGIN_ROOT, "pack.json")
CONTRACT = os.path.join(PLUGIN_ROOT, "rules", "RULES-CONTRACT.md")
MIN_NAVIGATOR = (0, 8, 0)

PLAN_FLOW = re.compile(
    r"subagent-driven-development|executing-plans|writing-plans|test-driven-development"
    r"|spec-coding|execute\s+(?:the\s+)?plan|выполн\w*\s+план"
    r"|\bworkflow\b|ultracode|dotnet-sdd|architecture-design|dotnet-feature|agentic-sdd-flow:feature",
    re.IGNORECASE,
)

ROSLYN_ACCESS = """\
## Roslyn access
Default: run `{bin_dir}/roslyn-query.py <project-or-solution> <tool> '<json-args>'` through Bash
(also available as bare `roslyn-query.py` when the plugin's bin/ is on PATH). First call per solution:
`get_project_graph`. An empty result, or a solution path that is not the one you meant, is a mis-bind —
never "clean code". Run `roslyn-query.py <solution> --restart` after switching branches. The
`mcp__cwm-roslyn-navigator__*` tools are a fallback that serves only the pinned solution."""

WORKING_BUDGET = """\
## Working budget
- Check the toolchain once before relying on it: `dotnet --version`. If it is missing, or
  `roslyn-query.py <solution> get_project_graph` fails or comes back empty after one retry with the
  explicit .sln path, do not restore, build, test or load again — switch to a static pass (Read, Grep)
  and say so in your report.
- 🔴 **Take the context from disk, never re-derive it.** When your prompt names a context pack
  (`.superpowers/sdd/context-pack.md`), read it as your first action and treat it as this run's truth for
  the solution layout, the target frameworks, the packages that decide conventions, the endpoint map, the
  DI registrations, the test project and the build/test commands. Do **not** run `get_project_graph`,
  `get_dependency_graph`, `get_nuget_packages`, `get_endpoint_map` or `get_di_registrations`, and do not
  hunt for the test project or probe which `dotnet test` syntax this repository uses — a PreToolUse hook
  refuses those calls and hands you the pack's own text instead. The same holds for any report path you
  are given (an implementer report, a diagnosis, a brief): read it rather than reconstructing what it says
  from the code. Spend your tool calls on the code your task is actually about. If a line of the pack is
  wrong, say so in your report — asking the same question a second time goes through.
- Never run `dotnet restore`, `dotnet build` or `dotnet test` more than twice for the same failure; a
  third identical failure is a blocked result, not another attempt.
- Ten minutes without a visible result (a commit, a finding, a written artefact) means stop: return
  your report with status blocked or done_with_concerns and what you tried.
- Every `dotnet` command runs through the Bash tool with `timeout: 120000` (two minutes) and never
  in the background; a restore or build that does not finish inside it is a failure to record, not a
  task to poll. Nothing waits on the network or on user input."""

SUBAGENT_HEADER = """\
<rules-contract enforcement="mandatory">
The rules below are project law: they outrank your task brief, your plan, and any skill you load.
Code that violates them is rejected by an automated hook on every Write/Edit, so writing it only
costs you a round trip.

asf-dotnet plugin root: {plugin_root} — the .NET agents/, skills/, rules/, knowledge/ and bin/ live
under it; use these absolute paths, never search the filesystem for them.

If you write or review C#, read the full rules before you start:
{rules_dir}/code-convention.md, single-type-per-file.md, common.md, test-convention.md
(and {rules_dir}/kit-overrides.md for where these conventions beat imported skill advice).

{roslyn}

{budget}

{contract}
</rules-contract>"""

PROMPT_HEADER = """\
<rules-contract enforcement="mandatory">
This flow produces code that must follow the rules below. They outrank the plan and any skill
you load, and a Write/Edit hook rejects violations automatically.

You are the controller. Two obligations that only you can meet:
1. Copy this contract into the plan's **Global Constraints** section, and into the
   `[GLOBAL_CONSTRAINTS]` block of every implementer and reviewer dispatch. A subagent
   reviewing against a brief that omits these rules will approve violating code.
2. Treat a violation found in review as an Important finding — it enters the fix loop.

{contract}
</rules-contract>"""

SESSION_HEADER = """\
<rules-contract enforcement="mandatory">
These conventions are injected by the asf-dotnet language pack. Full texts: {rules_dir}/.
asf-dotnet plugin root: {plugin_root} — the .NET agents/, skills/, rules/, knowledge/ and bin/ live
under it; use these absolute paths, never search the filesystem for them.
Entry point for .NET feature work: /asf-dotnet:dotnet-feature <TASK-KEY> <description>.
{navigator}
{contract}
</rules-contract>"""


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def pack_tag():
    """The tag bin/resolve.py reads to find this pack's manifest."""
    try:
        with open(MANIFEST, encoding="utf-8") as handle:
            version = json.load(handle).get("version", "")
    except (OSError, ValueError):
        version = ""
    return '<asf-pack name="asf-dotnet" version="%s" manifest="%s"/>' % (version, MANIFEST)


def project_dir_of(payload):
    return payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def mark_names_this_pack(payload):
    """Whether a fresh active-pack mark names this pack; None without one or on any failure."""
    try:
        with open(MANIFEST, encoding="utf-8") as handle:
            name = json.load(handle)["name"]
        return active_pack.names_pack(active_pack.read(project_dir_of(payload)), name)
    except Exception:
        return None


def marked_for_other_packs(payload):
    """True when a fresh active-pack mark names other packs only; any failure reads as no mark."""
    return mark_names_this_pack(payload) is False


def session_output(payload, block, notes):
    """The pack tag, then the pointer or, when a fresh mark names this pack, the full block."""
    text = block
    try:
        with open(MANIFEST, encoding="utf-8") as handle:
            manifest = json.load(handle)
        text = pack_pointer.session_text(payload, manifest, CONTRACT, block, notes,
                                         mark_names_this_pack(payload) is True)
    except Exception:
        text = block
    return pack_tag() + "\n" + text


def pretool(payload):
    """The session block as PreToolUse context on the session's first write to this pack's files."""
    try:
        with open(MANIFEST, encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not pack_pointer.wants_contract(payload, manifest, project_dir_of(payload)):
            return 0
        if pack_pointer.already_claimed(payload, manifest["name"]):
            return 0
        block = SESSION_HEADER.format(**build_fields(payload, "pretool"))
        output = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": block}})
        if not pack_pointer.claim(payload, manifest["name"]):
            return 0
    except Exception:
        return 0
    try:
        sys.stdout.write(output + "\n")
        sys.stdout.flush()
    except Exception:
        pack_pointer.release(payload, manifest["name"])
    return 0


def navigator_note():
    try:
        out = subprocess.run(["dotnet", "tool", "list", "--global"], capture_output=True,
                             text=True, timeout=8).stdout
    except (OSError, subprocess.SubprocessError):
        return "Roslyn navigator: `dotnet` not found — roslyn-query.py will fail until the .NET SDK is installed."
    match = re.search(r"cwm\.roslynnavigator\s+(\d+)\.(\d+)\.(\d+)", out, re.IGNORECASE)
    if not match:
        return "Roslyn navigator: CWM.RoslynNavigator is not installed; roslyn-query.py installs it on first use."
    version = tuple(int(part) for part in match.groups())
    if version < MIN_NAVIGATOR:
        return ("Roslyn navigator: CWM.RoslynNavigator %d.%d.%d is below 0.8.0 — run "
                "`dotnet tool update --global CWM.RoslynNavigator`." % version)
    return ""


def build_fields(payload, mode):
    rules_dir = os.path.join(PLUGIN_ROOT, "rules")
    return {"rules_dir": rules_dir, "contract": read(CONTRACT),
            "roslyn": ROSLYN_ACCESS.format(bin_dir=os.path.join(PLUGIN_ROOT, "bin")),
            "navigator": navigator_note(), "plugin_root": PLUGIN_ROOT, "budget": WORKING_BUDGET}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "subagent"
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if not os.path.exists(CONTRACT):
        return 0
    if mode not in ("session", "prompt", "pretool") and marked_for_other_packs(payload):
        return 0
    if mode == "pretool":
        return pretool(payload)
    fields = build_fields(payload, mode)

    if mode == "session":
        sys.stdout.write(session_output(payload, SESSION_HEADER.format(**fields), fields["navigator"]))
        return 0
    if mode == "prompt":
        if not PLAN_FLOW.search(payload.get("prompt", "")):
            return 0
        sys.stdout.write(PROMPT_HEADER.format(**fields))
        return 0
    context = SUBAGENT_HEADER.format(**fields)
    if agent_scope.wants_pointer(payload):
        preface = "asf-dotnet plugin root: {plugin_root}\n\n{roslyn}".format(**fields)
        context = agent_scope.pointer("rules-contract", preface, [CONTRACT], ' pack="asf-dotnet"')
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SubagentStart",
        "additionalContext": pack_tag() + "\n" + context,
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
