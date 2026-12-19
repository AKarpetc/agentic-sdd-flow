#!/usr/bin/env python3
"""Injects the asf-swift pack tag and the Swift rules contract.

Modes:
  session   SessionStart hook  — prints the pack tag, a pointer to the contract and toolchain notices (the
            contract itself when a fresh active-pack mark names this pack).
  subagent  SubagentStart hook — emits JSON additionalContext for every dispatched agent.
  prompt    UserPromptSubmit   — prints the contract when the prompt starts a plan-driven flow.
  pretool   PreToolUse         — the session block once per session, on the first write to a file the pack
            covers or a call of the entry skill.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))
import active_pack  # noqa: E402
import agent_scope  # noqa: E402
import pack_pointer  # noqa: E402
MANIFEST = os.path.join(PLUGIN_ROOT, "pack.json")
CONTRACT = os.path.join(PLUGIN_ROOT, "rules", "RULES-CONTRACT.md")
MARKERS = ("project.yml", "Package.swift", "*.xcodeproj", "*.xcworkspace")

PLAN_FLOW = re.compile(
    r"subagent-driven-development|executing-plans|writing-plans|test-driven-development"
    r"|spec-coding|execute\s+(?:the\s+)?plan|выполн\w*\s+план"
    r"|\bworkflow\b|ultracode|swift-sdd|swift-feature|architecture-design|agentic-sdd-flow:feature",
    re.IGNORECASE,
)

NAVIGATION = """\
## Code navigation
Use the LSP tool (definitions, references, hover, document and workspace symbols) on `.swift` files before Grep;
sourcekit-lsp (`xcrun sourcekit-lsp`) answers it. A SwiftPM package is indexed as is; an Xcode project resolves
across files after one build (or with a `buildServer.json` from xcode-build-server), otherwise per file. After an
edit the language server reports the file's diagnostics: fix them before moving on. Without the server, navigate
with Read and Grep and build (`ios-build`, `swift build`) instead."""

WORKING_BUDGET = """\
## Working budget
- Check the toolchain once: `xcrun swift --version`, `xcodegen --version` when the project has `project.yml`.
- 🔴 **Take the context from disk.** When your prompt names a context pack or a report path, read it first and do
  not re-derive what it says.
- Run one `xcodebuild` at a time on one simulator, through Bash with `timeout: 600000`; never two builds of the same
  project in parallel (DerivedData and the simulator are shared). `database is locked` in the log means another
  build runs: wait or build with `DERIVED_DATA=<dir>`.
- Regenerate with `xcodegen generate` after adding, moving or deleting a file or editing `project.yml`; commit the
  regenerated project with the code.
- The same failure three times is a blocked result, not another attempt; ten minutes without a visible result
  (a commit, a finding, a written file) means stop and report."""

SUBAGENT_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-swift">
The rules below are project law for Swift files: they outrank your task brief, your plan and any skill you load.
A Write/Edit hook checks every such file and reports the violations you introduce.

asf-swift plugin root: {plugin_root} — its agents/, skills/, scripts/ and rules/ live under it; use these
absolute paths, never search the filesystem for them.

{navigation}

{budget}

{contract}
</rules-contract>"""

PROMPT_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-swift">
This flow produces Swift that must follow the rules below. They outrank the plan and any skill you load, and a
Write/Edit hook reports violations automatically.

You are the controller. Two obligations that only you can meet:
1. Copy this contract into the plan's **Global Constraints** section, and into the
   `[GLOBAL_CONSTRAINTS]` block of every implementer and reviewer dispatch.
2. Treat a violation found in review as an Important finding — it enters the fix loop.

{contract}
</rules-contract>"""

SESSION_HEADER = """\
<rules-contract enforcement="mandatory" pack="asf-swift">
These conventions are injected by the asf-swift language pack and apply to the files its sourceGlobs match.
Full text: {contract_path}.
asf-swift plugin root: {plugin_root} — its agents/, skills/, scripts/ and rules/ live under it.
Entry point for Swift feature work: /asf-swift:swift-feature <TASK-KEY> <description>.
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
    return '<asf-pack name="asf-swift" version="%s" manifest="%s"/>' % (version, MANIFEST)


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


def swift_root(project_dir):
    """The directory holding a Swift project marker: the project dir, its `ios/` folder or a parent (3 levels)."""
    current = os.path.abspath(project_dir)
    candidates = [current, os.path.join(current, "ios")]
    for _ in range(2):
        parent = os.path.dirname(current)
        if parent == current:
            break
        candidates.append(parent)
        current = parent
    for directory in candidates:
        if any(glob.glob(os.path.join(glob.escape(directory), marker)) for marker in MARKERS):
            return directory
    return None


def xcrun_find(tool):
    """The tool's path in the active Xcode toolchain, or None."""
    if not shutil.which("xcrun"):
        return None
    try:
        proc = subprocess.run(["xcrun", "--find", tool], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def toolchain_notes(project_dir, which=shutil.which, find=xcrun_find):
    """One line per missing tool, only for a Swift project."""
    root = swift_root(project_dir)
    if root is None:
        return []
    notes = []
    if not which("xcrun"):
        notes.append("asf-swift: `xcrun` is not on PATH (install Xcode or its command line tools) — the write gate "
                     "skips every write and sourcekit-lsp navigation is unavailable this session.")
    else:
        if not find("swift-format"):
            notes.append("asf-swift: `swift-format` is not in the Xcode toolchain — the write gate checks syntax "
                         "and added lines only.")
        if not find("sourcekit-lsp"):
            notes.append("asf-swift: sourcekit-lsp is not in the Xcode toolchain — navigate with Read and Grep.")
    if os.path.isfile(os.path.join(root, "project.yml")) and not which("xcodegen"):
        notes.append("asf-swift: `xcodegen` is not on PATH — `brew install xcodegen` before adding or moving files.")
    if os.path.isfile(os.path.join(root, ".swiftlint.yml")) and not which("swiftlint"):
        notes.append("asf-swift: the project has .swiftlint.yml but `swiftlint` is not on PATH — the write gate "
                     "uses the pack's swift-format rules instead.")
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
        preface = "asf-swift plugin root: {plugin_root}\n\n{navigation}".format(**fields)
        context = agent_scope.pointer("rules-contract", preface, [CONTRACT], ' pack="asf-swift"')
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SubagentStart",
        "additionalContext": pack_tag() + "\n" + context,
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
