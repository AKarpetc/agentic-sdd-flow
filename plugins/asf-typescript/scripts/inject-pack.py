#!/usr/bin/env python3
"""Injects the asf-typescript pack tag and the TypeScript rules contract.

Modes:
  session   SessionStart hook  — prints the pack tag, a pointer to the contract and toolchain notices (the
            contract itself when a fresh active-pack mark names this pack).
  subagent  SubagentStart hook — emits JSON additionalContext for every dispatched agent.
  prompt    UserPromptSubmit   — prints the contract when the prompt starts a plan-driven flow.
  pretool   PreToolUse         — the session block once per session, on the first write to a file the pack
            covers or a call of the entry skill.
"""

import json
import os
import re
import shutil
import sys

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(PLUGIN_ROOT, "pack.json")
CONTRACT = os.path.join(PLUGIN_ROOT, "rules", "RULES-CONTRACT.md")
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))
import active_pack  # noqa: E402
import agent_scope  # noqa: E402
import pack_pointer  # noqa: E402
import ts_toolchain  # noqa: E402

PLAN_FLOW = re.compile(
    r"subagent-driven-development|executing-plans|writing-plans|test-driven-development"
    r"|spec-coding|execute\s+(?:the\s+)?plan|выполн\w*\s+план"
    r"|\bworkflow\b|ultracode|ts-sdd|ts-feature|architecture-design|agentic-sdd-flow:feature",
    re.IGNORECASE,
)

NAVIGATION = """\
## Code navigation
Use the LSP tool (definitions, references, hover, document and workspace symbols) on `.ts`, `.tsx`, `.js`
and `.jsx` files before Grep; `typescript-language-server` answers it. After every edit the language server
reports the file's type errors: fix them before moving on. Without the server, navigate with Read and Grep
and run the project's `typecheck` script instead."""

WORKING_BUDGET = """\
## Working budget
- Check the toolchain once: `node --version` and the package manager the lock file names. Install
  dependencies once (`npm ci` when `package-lock.json` exists) and again only when `package.json` changed.
- 🔴 **Take the context from disk.** When your prompt names a context pack or a report path, read it first
  and do not re-derive what it says.
- Run tests through Bash with `timeout: 120000`, never in watch mode (`vitest run`, not `vitest`). Never
  leave a dev server (`wrangler dev`, `vite`) running after the command that started it.
- The same failure three times is a blocked result, not another attempt; ten minutes without a visible
  result (a commit, a finding, a written file) means stop and report."""

SUBAGENT_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-typescript">
The rules below are project law for TypeScript and JavaScript files: they outrank your task brief, your plan
and any skill you load. A Write/Edit hook lints every such file and reports the violations you introduce.

asf-typescript plugin root: {plugin_root} — its agents/, skills/ and rules/ live under it; use these
absolute paths, never search the filesystem for them.

{navigation}

{budget}

{contract}
</rules-contract>"""

PROMPT_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-typescript">
This flow produces TypeScript or JavaScript that must follow the rules below. They outrank the plan and any
skill you load, and a Write/Edit hook reports violations automatically.

You are the controller. Two obligations that only you can meet:
1. Copy this contract into the plan's **Global Constraints** section, and into the
   `[GLOBAL_CONSTRAINTS]` block of every implementer and reviewer dispatch.
2. Treat a violation found in review as an Important finding — it enters the fix loop.

{contract}
</rules-contract>"""

SESSION_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-typescript">
These conventions are injected by the asf-typescript language pack and apply to the files its sourceGlobs
match. Full text: {contract_path}.
asf-typescript plugin root: {plugin_root} — its agents/, skills/ and rules/ live under it.
Entry point for TypeScript or JavaScript feature work: /asf-typescript:ts-feature <TASK-KEY> <description>.
{notes}
{contract}
</rules-contract>"""


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def pack_tag():
    """The tag bin/resolve.py reads to find this pack's manifest."""
    try:
        version = json.loads(read(MANIFEST)).get("version", "")
    except (OSError, ValueError):
        version = ""
    return '<asf-pack name="asf-typescript" version="%s" manifest="%s"/>' % (version, MANIFEST)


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


def has_package_json(project_dir):
    current = os.path.abspath(project_dir)
    for _ in range(3):
        if os.path.isfile(os.path.join(current, "package.json")):
            return True
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return False


def toolchain_notes(project_dir, which=shutil.which, start=None):
    """One line per missing tool, only for a JavaScript or TypeScript project; starts the ESLint install."""
    if not has_package_json(project_dir):
        return []
    notes = []
    if not which("node"):
        notes.append("asf-typescript: `node` is not on PATH — the lint gate skips every write this session.")
    elif not ts_toolchain.is_ready():
        if (start or ts_toolchain.start_install)() or ts_toolchain.is_installing():
            notes.append("asf-typescript: installing ESLint into %s in the background; the lint gate skips "
                         "writes until it is ready." % ts_toolchain.cache_dir())
        else:
            notes.append("asf-typescript: ESLint is not installed and cannot be installed now (no npm or "
                         "ASF_TS_NO_INSTALL=1); the lint gate skips every write.")
    if not which("typescript-language-server"):
        notes.append("asf-typescript: `typescript-language-server` is not on PATH — `npm install -g "
                     "typescript-language-server typescript` enables LSP navigation and type diagnostics.")
    return notes


def build_fields(payload, mode):
    fields = {"contract": read(CONTRACT), "contract_path": CONTRACT, "plugin_root": PLUGIN_ROOT,
              "navigation": NAVIGATION, "budget": WORKING_BUDGET, "notes": ""}
    if mode in ("session", "pretool"):
        project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
        fields["notes"] = "".join(note + "\n" for note in toolchain_notes(project_dir))
    return fields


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
        sys.stdout.write(session_output(payload, SESSION_HEADER.format(**fields), fields["notes"]))
        return 0
    if mode == "prompt":
        if not PLAN_FLOW.search(payload.get("prompt", "") or ""):
            return 0
        sys.stdout.write(PROMPT_HEADER.format(**fields))
        return 0
    context = SUBAGENT_HEADER.format(**fields)
    if agent_scope.wants_pointer(payload):
        preface = "asf-typescript plugin root: {plugin_root}\n\n{navigation}".format(**fields)
        context = agent_scope.pointer("rules-contract", preface, [CONTRACT], ' pack="asf-typescript"')
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SubagentStart",
        "additionalContext": pack_tag() + "\n" + context,
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
