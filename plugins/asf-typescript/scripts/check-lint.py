#!/usr/bin/env python3
"""PostToolUse gate: lints a written TypeScript or JavaScript file and reports only the violations the edit added.

The file before the edit comes from the hook payload (`originalFile`, or the edit reversed), else from git
HEAD. The project's ESLint config wins when ESLint is installed in the project; elsewhere the pack's
baseline runs from the cache that ts_toolchain.py installs. `gate.mode` in pack.json decides the outcome:
`advisory` → exit 0 with the findings as additional context; `blocking` → exit 2 with them on stderr.
A missing node, a missing cache, a timeout or a crash is a silent skip.
"""

import json
import os
import re
import shutil
import subprocess
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import gate_baseline  # noqa: E402
import ts_toolchain  # noqa: E402

RUNNER = os.path.join(SCRIPTS, "eslint-runner.mjs")
SOURCE = re.compile(r"\.(?:ts|tsx|mts|cts|js|jsx|mjs|cjs)$")
EXCLUDED = re.compile(r"(?:^|[/\\])(?:node_modules|dist|build|coverage|\.wrangler|\.stryker-tmp|generated)[/\\]"
                      r"|\.d\.(?:ts|mts|cts)$")
CONFIG_NAMES = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
                "eslint.config.mts", "eslint.config.cts", ".eslintrc", ".eslintrc.js", ".eslintrc.cjs",
                ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml")
MAX_LISTED = 15


def gate_settings():
    try:
        with open(os.path.join(PLUGIN_ROOT, "pack.json"), encoding="utf-8") as handle:
            gate = json.load(handle).get("gate") or {}
    except (OSError, ValueError):
        gate = {}
    return {"mode": gate.get("mode", "advisory"), "budgetSeconds": gate.get("budgetSeconds", 3)}


def hook_file_path(payload):
    for source, key in (("tool_response", "filePath"), ("tool_input", "file_path")):
        block = payload.get(source)
        if isinstance(block, dict) and block.get(key):
            return block[key]
    return None


def is_source(path):
    return bool(SOURCE.search(path)) and not EXCLUDED.search(path)


def package_root(path):
    """The nearest directory above the file that holds a package.json."""
    current = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.isfile(os.path.join(current, "package.json")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _has_eslint_config(root):
    if any(os.path.isfile(os.path.join(root, name)) for name in CONFIG_NAMES):
        return True
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as handle:
            return "eslintConfig" in json.load(handle)
    except (OSError, ValueError, TypeError):
        return False


def project_eslint(root):
    """The directory whose node_modules holds the project's ESLint, when the project configures its own."""
    if not _has_eslint_config(root):
        return None
    current = root
    for _ in range(4):
        if os.path.isfile(os.path.join(current, "node_modules", "eslint", "package.json")):
            return current
        if os.path.exists(os.path.join(current, ".git")):
            return None
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


def _reverse_edits(after, edits):
    text = after
    for edit in reversed(edits):
        old, new = edit.get("old_string"), edit.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or new not in text:
            return None
        text = text.replace(new, old) if edit.get("replace_all") else text.replace(new, old, 1)
    return text


def git_head(path):
    directory = os.path.dirname(os.path.abspath(path))
    try:
        top = subprocess.run(["git", "-C", directory, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if top.returncode != 0:
            return None
        rel = os.path.relpath(os.path.abspath(path), top.stdout.strip())
        show = subprocess.run(["git", "-C", directory, "show", "HEAD:" + rel.replace(os.sep, "/")],
                              capture_output=True, text=True, timeout=5)
        return show.stdout if show.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def before_text(payload, path, after):
    """The file as it was before this write; an empty string for a file the write created."""
    response = payload.get("tool_response")
    if isinstance(response, dict) and "originalFile" in response:
        return response.get("originalFile") or ""
    tool_input = payload.get("tool_input") or {}
    edits = tool_input.get("edits") if isinstance(tool_input.get("edits"), list) else None
    if edits is None and "old_string" in tool_input:
        edits = [tool_input]
    if edits:
        reversed_text = _reverse_edits(after, edits)
        if reversed_text is not None:
            return reversed_text
    head = git_head(path)
    return head if head is not None else ""


def lint(node, eslint_from, mode, cwd, path, before, after, budget):
    """{before: [...], after: [...]} from the runner, or None when it cannot answer within the budget."""
    request = json.dumps({"eslintFrom": eslint_from, "mode": mode, "cwd": cwd, "filePath": os.path.abspath(path),
                          "before": before, "after": after})
    try:
        proc = subprocess.run([node, RUNNER], input=request, capture_output=True, text=True, timeout=budget, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(payload, dict):
        return 0
    path = hook_file_path(payload)
    if not path or not is_source(path) or not os.path.isfile(path):
        return 0
    root = package_root(path)
    if root is None:
        return 0
    node = shutil.which("node")
    if not node:
        return 0
    eslint_from = project_eslint(root)
    mode = "project"
    if eslint_from is None:
        mode = "pack"
        eslint_from = ts_toolchain.cache_dir()
        if not ts_toolchain.is_ready(eslint_from):
            ts_toolchain.start_install(eslint_from)
            return 0
    try:
        with open(path, encoding="utf-8-sig") as handle:
            after = handle.read()
    except (OSError, UnicodeDecodeError):
        return 0

    settings = gate_settings()
    result = lint(node, eslint_from, mode, root, path, before_text(payload, path, after), after,
                  settings["budgetSeconds"])
    if result is None:
        return 0
    introduced = gate_baseline.filter_new_violations(
        result.get("before"), result.get("after"), key_fn=lambda item: (item.get("rule"), item.get("message")))
    if not introduced:
        return 0

    name = os.path.basename(path)
    lines = ["  %s:%s [%s] %s" % (name, item.get("line", 0), item.get("rule"), item.get("message"))
             for item in introduced[:MAX_LISTED]]
    if len(introduced) > MAX_LISTED:
        lines.append("  … and %d more" % (len(introduced) - MAX_LISTED))
    source = "the project's ESLint config" if mode == "project" else "the asf-typescript baseline"
    if settings["mode"] == "blocking":
        sys.stderr.write("🔴 New lint violations in %s (%s) — fix before continuing:\n%s\n"
                         % (name, source, "\n".join(lines)))
        return 2
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": "Lint (advisory, %s) — new in %s; fix them before the task is done:\n%s"
                             % (source, name, "\n".join(lines)),
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
