#!/usr/bin/env python3
"""PostToolUse gate: checks a written Python file with ruff and reports only the violations the edit added.

The file before the edit comes from the hook payload (`originalFile`, or the edit reversed), else from git
HEAD; ruff reads both versions from stdin. The project's ruff config replaces the pack's rule selection when
it has one. Rules in `gate.block` are violations to fix; every other finding is report-only. `gate.mode`
decides the outcome: `advisory` → exit 0 with the findings as additional context; `blocking` → exit 2 when a
blocking rule is new. A missing ruff, a timeout or a crash is a silent skip.
"""

import ast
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

SOURCE = re.compile(r"\.pyi?$")
EXCLUDED = re.compile(r"(?:^|[/\\])(?:\.venv|venv|site-packages|__pycache__|build|dist|\.tox|\.pytest_cache"
                      r"|\.mypy_cache|[^/\\]+\.egg-info)[/\\]")
ROOT_MARKERS = ("pyproject.toml", "ruff.toml", ".ruff.toml", "setup.cfg", "setup.py")
RUFF_SECTION = re.compile(r"^\[tool\.ruff[\].]", re.MULTILINE)
REQUIRES_PYTHON = re.compile(r"""^requires-python\s*=\s*["'][^"'\d]*3\.(\d+)""", re.MULTILINE)
RULE = re.compile(r"^([A-Z]+)(\d*)$")
TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore(?!\[)")
FALLBACK_SELECT = ["E9", "F"]
MAX_LISTED = 15

TIMEOUT_CALLS = {
    "requests.get", "requests.post", "requests.put", "requests.patch", "requests.delete", "requests.head",
    "requests.options", "requests.request", "urllib.request.urlopen", "subprocess.run", "subprocess.call",
    "subprocess.check_call", "subprocess.check_output",
}
POSITIONAL_TIMEOUT = {"urllib.request.urlopen": 2}


def gate_settings():
    try:
        with open(os.path.join(PLUGIN_ROOT, "pack.json"), encoding="utf-8") as handle:
            gate = json.load(handle).get("gate") or {}
    except (OSError, ValueError):
        gate = {}
    return {"mode": gate.get("mode", "advisory"), "budgetSeconds": gate.get("budgetSeconds", 3),
            "targetVersion": gate.get("targetVersion", "py39"), "block": list(gate.get("block") or FALLBACK_SELECT),
            "report": list(gate.get("report") or [])}


def hook_file_path(payload):
    for source, key in (("tool_response", "filePath"), ("tool_input", "file_path")):
        block = payload.get(source)
        if isinstance(block, dict) and block.get(key):
            return block[key]
    return None


def is_source(path):
    return bool(SOURCE.search(path)) and not EXCLUDED.search(path)


def matches(code, prefixes):
    """True when a rule code falls under one of the prefixes: `F` covers F401, not FBT001; `E9` covers E999."""
    parsed = RULE.match(code or "")
    if not parsed:
        return False
    for prefix in prefixes:
        wanted = RULE.match(prefix)
        if wanted and wanted.group(1) == parsed.group(1) and parsed.group(2).startswith(wanted.group(2)):
            return True
    return False


def project_root(path):
    """The nearest directory above the file with a Python project marker, else the git top-level."""
    current = os.path.dirname(os.path.abspath(path))
    while True:
        if any(os.path.isfile(os.path.join(current, name)) for name in ROOT_MARKERS):
            return current
        if os.path.exists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return os.path.dirname(os.path.abspath(path))
        current = parent


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return ""


def project_ruff_config(root):
    if any(os.path.isfile(os.path.join(root, name)) for name in ("ruff.toml", ".ruff.toml")):
        return True
    return bool(RUFF_SECTION.search(_read(os.path.join(root, "pyproject.toml"))))


def target_version(root, default):
    found = REQUIRES_PYTHON.search(_read(os.path.join(root, "pyproject.toml")))
    return "py3%s" % found.group(1) if found else default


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


def read_after(path):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return None


def ruff_findings(ruff, text, path, root, select, target, budget):
    """[{rule, line, message}] for `text` checked as `path`, or None when ruff cannot answer in time.

    `select=None` runs the project's own config; otherwise the pack's selection in isolated mode, falling back
    to syntax and pyflakes when this ruff does not know a selected rule."""
    for chosen in ([None] if select is None else [select, FALLBACK_SELECT]):
        argv = [ruff, "check", "--no-cache", "--exit-zero", "--output-format", "json", "--stdin-filename", path]
        if chosen is not None:
            argv += ["--isolated", "--select", ",".join(chosen), "--target-version", target]
        try:
            proc = subprocess.run(argv + ["-"], input=text, capture_output=True, text=True, timeout=budget, cwd=root)
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            continue
        try:
            raw = json.loads(proc.stdout or "[]")
        except ValueError:
            return None
        return [{"rule": item.get("code") or "E999", "line": (item.get("location") or {}).get("row", 0),
                 "message": item.get("message", "")} for item in raw if isinstance(item, dict)]
    return None


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _aliases(tree):
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = node.module + "." + alias.name
    return names


def _missing_timeouts(tree):
    names = _aliases(tree)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        dotted = _dotted(node.func)
        if not dotted:
            continue
        head, _, rest = dotted.partition(".")
        target = names.get(head, head) + ("." + rest if rest else "")
        if target not in TIMEOUT_CALLS:
            continue
        if any(keyword.arg in (None, "timeout") for keyword in node.keywords):
            continue
        if len(node.args) > POSITIONAL_TIMEOUT.get(target, 99):
            continue
        found.append({"rule": "ASF100", "line": node.lineno,
                      "message": "`%s` call without `timeout=`" % target.replace("urllib.request.", "")})
    return found


def python_checks(text):
    """The pack's own checks: calls without a timeout (ASF100), `# type: ignore` without a code (ASF101)."""
    try:
        found = _missing_timeouts(ast.parse(text))
    except (SyntaxError, ValueError):
        found = []
    for number, line in enumerate(text.splitlines(), 1):
        if TYPE_IGNORE.search(line):
            found.append({"rule": "ASF101", "line": number, "message": "`# type: ignore` without an error code"})
    return sorted(found, key=lambda item: item["line"])


def _listing(name, items):
    lines = ["  %s:%s [%s] %s" % (name, item.get("line", 0), item.get("rule"), item.get("message"))
             for item in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append("  … and %d more" % (len(items) - MAX_LISTED))
    return "\n".join(lines)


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
    ruff = shutil.which("ruff")
    if not ruff:
        return 0
    after = read_after(path)
    if after is None:
        return 0
    settings = gate_settings()
    root = project_root(path)
    own_config = project_ruff_config(root)
    select = None if own_config else [c for c in settings["block"] + settings["report"] if not c.startswith("ASF")]
    target = target_version(root, settings["targetVersion"])
    before = before_text(payload, path, after)
    budget = max(0.5, settings["budgetSeconds"] / 2.0)
    found_before = ruff_findings(ruff, before, os.path.abspath(path), root, select, target, budget)
    found_after = ruff_findings(ruff, after, os.path.abspath(path), root, select, target, budget)
    if found_before is None or found_after is None:
        return 0
    introduced = gate_baseline.filter_new_violations(
        found_before + python_checks(before), found_after + python_checks(after),
        key_fn=lambda item: (item.get("rule"), item.get("message")))
    if not introduced:
        return 0

    introduced.sort(key=lambda item: item.get("line", 0))
    name = os.path.basename(path)
    blocking = [item for item in introduced if matches(item["rule"], settings["block"])]
    report = [item for item in introduced if not matches(item["rule"], settings["block"])]
    source = "the project's ruff config" if own_config else "the asf-python rule set"
    report_text = ("Report-only — not counted; fix when the line is yours anyway:\n%s" % _listing(name, report)
                   if report else "")
    if settings["mode"] == "blocking" and blocking:
        sys.stderr.write("🔴 %d blocking ruff violation(s) new in %s (%s) — fix before continuing:\n%s\n%s"
                         % (len(blocking), name, source, _listing(name, blocking),
                            report_text + "\n" if report_text else ""))
        return 2
    parts = []
    if blocking:
        parts.append("Blocking set — fix before the task is done:\n%s" % _listing(name, blocking))
    if report_text:
        parts.append(report_text)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": "Ruff (%s, %s) — new in %s.\n%s"
                             % (settings["mode"], source, name, "\n".join(parts)),
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
