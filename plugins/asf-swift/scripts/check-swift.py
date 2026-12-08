#!/usr/bin/env python3
"""PostToolUse gate: checks a written Swift file and reports only the violations the edit added.

Checks: `swiftc -parse`; the project's swiftlint when it has `.swiftlint.yml` and swiftlint is installed, else
`swift format lint` with the three rules of swift-format-gate.json; and line rules on the source (print,
fatalError, NavigationView, ObservableObject, NSLocalizedString, DispatchQueue, unexplained unchecked Sendable,
secret-looking literals). Test files get the syntax and secret checks only. A hand edit of `project.pbxproj` next
to a `project.yml` is reported too. The file before the edit comes from the hook payload (`originalFile`, or the
edit reversed), else from git HEAD. `gate.mode` in pack.json decides the outcome: `advisory` → exit 0 with the
findings as additional context; `blocking` → exit 2 with them on stderr. A missing tool or a timeout skips that
check silently.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import gate_baseline  # noqa: E402

FORMAT_CONFIG = os.path.join(SCRIPTS, "swift-format-gate.json")
FORMAT_RULES = ("NeverForceUnwrap", "NeverUseForceTry", "NeverUseImplicitlyUnwrappedOptionals")
SOURCE = re.compile(r"\.swift$")
EXCLUDED = re.compile(r"(?:^|[/\\])(?:build|\.build|DerivedData|Pods|Carthage|\.swiftpm)[/\\]|\.generated\.swift$")
TEST_PATH = re.compile(r"(?:^|[/\\])[^/\\]*Tests[/\\]|Tests\.swift$")
DIAGNOSTIC = re.compile(r"^[^\n]*?:(\d+):\d+: (?:warning|error): \[(\w+)\] (.*)$", re.MULTILINE)
PARSE_ERROR = re.compile(r"^<stdin>:(\d+):\d+: error: (.*)$", re.MULTILINE)
STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
MAX_LISTED = 15

LINE_RULES = (
    ("no-print", re.compile(r"(?<![\w.])(?:print|debugPrint)\("), "log through os.Logger, not print"),
    ("no-fatal-error", re.compile(r"\bfatalError\("), "throw a typed error instead of fatalError"),
    ("navigation-view", re.compile(r"\bNavigationView\b"), "use NavigationStack or NavigationSplitView"),
    ("observable-object", re.compile(r"\bObservableObject\b"), "use @Observable (Observation framework)"),
    ("localized-string", re.compile(r"\bNSLocalizedString\("), "use String(localized:) with a string catalog"),
    ("dispatch-queue", re.compile(r"\bDispatchQueue\."), "use async/await or an actor, not DispatchQueue"),
)
UNCHECKED = re.compile(r"@unchecked\s+Sendable|nonisolated\(unsafe\)")
SECRET = re.compile(
    r"(?i)\b\w*(?:api_?key|secret|token|password|passwd)\w*\s*[:=]\s*\"[^\"\s]{12,}\""
    r"|\"(?:(?:sk|pk|rk)_(?:live|test)_\w{10,}|ghp_\w{20,}|AKIA[0-9A-Z]{16}|xox[abpr]-[\w-]{10,})\"")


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


def is_test(path):
    return bool(TEST_PATH.search(path))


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


def _run(argv, text, deadline, cwd=None):
    """(exit code, stdout + stderr) of a tool fed `text` on stdin, or None when it cannot run in time."""
    remaining = deadline - time.monotonic()
    if remaining <= 0.05:
        return None
    try:
        proc = subprocess.run(argv, input=text, capture_output=True, text=True, timeout=remaining, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.returncode, proc.stdout + proc.stderr


def _source_line(lines, number):
    return lines[number - 1].strip() if 0 < number <= len(lines) else ""


def parse_findings(text, deadline):
    if not shutil.which("xcrun"):
        return []
    result = _run(["xcrun", "swiftc", "-parse", "-"], text, deadline)
    if result is None or result[0] == 0:
        return []
    return [{"rule": "syntax", "line": int(m.group(1)), "message": m.group(2), "text": m.group(2)}
            for m in PARSE_ERROR.finditer(result[1])]


def format_findings(text, path, deadline):
    if not shutil.which("xcrun"):
        return []
    result = _run(["xcrun", "swift", "format", "lint", "--configuration", FORMAT_CONFIG,
                   "--assume-filename", path, "-"], text, deadline)
    if result is None:
        return []
    lines = text.splitlines()
    return [{"rule": m.group(2), "line": int(m.group(1)), "message": m.group(3),
             "text": _source_line(lines, int(m.group(1)))}
            for m in DIAGNOSTIC.finditer(result[1]) if m.group(2) in FORMAT_RULES]


def swiftlint_findings(text, path, config, deadline):
    result = _run(["swiftlint", "lint", "--use-stdin", "--quiet", "--reporter", "json", "--config", config],
                  text, deadline, cwd=os.path.dirname(config))
    if result is None:
        return []
    try:
        items = json.loads(result[1][result[1].find("["):] or "[]")
    except ValueError:
        return []
    lines = text.splitlines()
    return [{"rule": item.get("rule_id", "swiftlint"), "line": item.get("line") or 0,
             "message": item.get("reason", ""), "text": _source_line(lines, item.get("line") or 0)}
            for item in items if isinstance(item, dict)]


def line_findings(text, test):
    found = []
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith("//") or stripped.startswith("*") or stripped.startswith("/*"):
            continue
        if SECRET.search(raw):
            found.append({"rule": "secret-literal", "line": number, "text": stripped,
                          "message": "read keys and tokens from a git-ignored .xcconfig or the Keychain"})
        if test:
            continue
        code = STRING.sub('""', raw.split("//", 1)[0])
        for rule, pattern, message in LINE_RULES:
            if pattern.search(code):
                found.append({"rule": rule, "line": number, "message": message, "text": stripped})
        if UNCHECKED.search(code) and "//" not in raw:
            found.append({"rule": "unchecked-sendable", "line": number, "text": stripped,
                          "message": "give @unchecked Sendable / nonisolated(unsafe) a one-line reason comment"})
    return found


def swiftlint_config(path):
    """The nearest .swiftlint.yml above the file, up to the repository root."""
    current = os.path.dirname(os.path.abspath(path))
    while True:
        candidate = os.path.join(current, ".swiftlint.yml")
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(current)
        if parent == current or os.path.exists(os.path.join(current, ".git")):
            return None
        current = parent


def findings(text, path, test, deadline):
    """Every violation of the pack's checks in `text`, each {rule, line, message, text}."""
    result = parse_findings(text, deadline)
    if not test:
        config = swiftlint_config(path)
        if config and shutil.which("swiftlint"):
            result += swiftlint_findings(text, path, config, deadline)
        else:
            result += format_findings(text, path, deadline)
    return result + line_findings(text, test)


def pbxproj_finding(path):
    """A hand edit of a project XcodeGen generates."""
    if os.path.basename(path) != "project.pbxproj":
        return None
    project_dir = os.path.dirname(os.path.dirname(os.path.abspath(path)))
    if not os.path.isfile(os.path.join(project_dir, "project.yml")):
        return None
    return {"rule": "xcodegen", "line": 0,
            "message": "project.pbxproj is generated: edit project.yml and run `xcodegen generate` instead"}


def report(name, introduced, settings):
    lines = ["  %s:%s [%s] %s" % (name, item.get("line", 0), item.get("rule"), item.get("message"))
             for item in introduced[:MAX_LISTED]]
    if len(introduced) > MAX_LISTED:
        lines.append("  … and %d more" % (len(introduced) - MAX_LISTED))
    if settings["mode"] == "blocking":
        sys.stderr.write("🔴 New Swift violations in %s — fix before continuing:\n%s\n" % (name, "\n".join(lines)))
        return 2
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": "Swift gate (advisory) — new in %s; fix them before the task is done:\n%s"
                             % (name, "\n".join(lines)),
    }}))
    return 0


def scan(root, seconds_per_file=10):
    """Every violation in the Swift files under `root`, each with its repository-relative `file`."""
    result = []
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in ("build", "DerivedData", "Pods"))
        for name in sorted(filenames):
            path = os.path.join(directory, name)
            rel = os.path.relpath(path, root)
            if not is_source(rel):
                continue
            try:
                with open(path, encoding="utf-8-sig") as handle:
                    text = handle.read()
            except (OSError, UnicodeDecodeError):
                continue
            for item in findings(text, path, is_test(rel), time.monotonic() + seconds_per_file):
                result.append(dict(item, file=rel))
    return result


def main():
    if sys.argv[1:2] == ["--scan"]:
        items = scan(os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "."))
        for item in items:
            print("%s:%s [%s] %s" % (item["file"], item["line"], item["rule"], item["message"]))
        return 1 if items else 0
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(payload, dict):
        return 0
    path = hook_file_path(payload)
    if not path or not os.path.isfile(path):
        return 0
    settings = gate_settings()
    pbx = pbxproj_finding(path)
    if pbx:
        return report(os.path.basename(path), [pbx], settings)
    if not is_source(path):
        return 0
    try:
        with open(path, encoding="utf-8-sig") as handle:
            after = handle.read()
    except (OSError, UnicodeDecodeError):
        return 0

    deadline = time.monotonic() + settings["budgetSeconds"] - 0.3
    test = is_test(path)
    before = findings(before_text(payload, path, after), path, test, deadline)
    current = findings(after, path, test, deadline)
    introduced = gate_baseline.filter_new_violations(
        before, current, key_fn=lambda item: (item.get("rule"), item.get("text")))
    if not introduced:
        return 0
    return report(os.path.basename(path), introduced, settings)


if __name__ == "__main__":
    sys.exit(main())
