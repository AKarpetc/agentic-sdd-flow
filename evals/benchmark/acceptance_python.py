#!/usr/bin/env python3
"""Checks on a finished workspace of a Python fixture (fixtures.json `kind: python`): every file parses, the
repository's own tests, the hidden acceptance suite the session never saw, ruff violations against the
asf-python gate rules, and git hygiene.

The hidden suite (`<fixture>/acceptance/`) is copied into the workspace as `acceptance_hidden/` only for its
run and removed afterwards; every test function or method in it is one acceptance check. `runner` in the
fixture says whether it runs under pytest or stdlib unittest.
"""

import ast
import glob
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PY_ROOT = os.path.join(REPO, "plugins", "asf-python")
HIDDEN_DIR = "acceptance_hidden"
TEST_NAME = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(", re.MULTILINE)
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", HIDDEN_DIR}
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", NO_COLOR="1")

UNITTEST_RUNNER = """
import json, sys, unittest
class Recorder(unittest.TextTestResult):
    statuses = {}
    def _set(self, test, status):
        Recorder.statuses[test.id().rsplit(".", 1)[-1]] = status
    def addSuccess(self, test):
        super().addSuccess(test); self._set(test, "passed")
    def addFailure(self, test, err):
        super().addFailure(test, err); self._set(test, "failed")
    def addError(self, test, err):
        super().addError(test, err); self._set(test, "error")
    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._set(test, "skipped")
suite = unittest.defaultTestLoader.discover(sys.argv[1], top_level_dir=".")
unittest.TextTestRunner(resultclass=Recorder, verbosity=0).run(suite)
with open(sys.argv[2], "w") as handle:
    json.dump(Recorder.statuses, handle)
"""


def sh(args, cwd, timeout=600):
    try:
        proc = subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        return 124, "timeout: %s" % error
    return proc.returncode, proc.stdout + proc.stderr


def hidden_titles(acceptance_dir):
    titles = []
    for path in sorted(glob.glob(os.path.join(acceptance_dir, "test_*.py"))):
        with open(path, encoding="utf-8") as handle:
            titles += TEST_NAME.findall(handle.read())
    return titles


def source_files(workspace):
    for current, dirs, files in os.walk(workspace):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.join(current, name)


def build(workspace):
    errors = []
    for path in source_files(workspace):
        try:
            with open(path, encoding="utf-8") as handle:
                ast.parse(handle.read(), filename=path)
        except (SyntaxError, ValueError, UnicodeDecodeError) as error:
            errors.append("%s: %s" % (os.path.relpath(path, workspace), error))
    return {"ok": not errors, "errors": len(errors), "tail": "\n".join(errors[:10])}


def own_tests(workspace, command):
    argv = shlex.split(command)
    if argv and argv[0] == "python3":
        argv[0] = sys.executable
    code, out = sh(argv, workspace)
    passed = failed = total = 0
    ran = re.search(r"^Ran (\d+) tests?", out, re.MULTILINE)
    summary = [line for line in out.splitlines() if re.search(r"\bin [\d.]+s\b", line)]
    if ran:
        total = int(ran.group(1))
        problems = re.search(r"FAILED \(([^)]*)\)", out)
        failed = sum(int(n) for n in re.findall(r"(?:failures|errors)=(\d+)", problems.group(1))) if problems else 0
        passed = total - failed
    elif summary:
        count = lambda word: int((re.search(r"(\d+) %s" % word, summary[-1]) or [0, 0])[1])
        failed, passed = count("failed") + count("error"), count("passed")
        total = failed + passed
    return {"ok": code == 0, "passed": passed, "failed": failed, "total": total, "tail": out[-800:]}


def _pytest_statuses(workspace, tmp):
    report = os.path.join(tmp, "report.xml")
    _, out = sh([sys.executable, "-m", "pytest", HIDDEN_DIR, "-q", "-p", "no:cacheprovider", "-o", "addopts=",
                 "--junitxml=" + report], workspace)
    statuses = {}
    if os.path.exists(report):
        for case in ElementTree.parse(report).getroot().iter("testcase"):
            failed = any(child.tag in ("failure", "error", "skipped") for child in case)
            statuses[case.get("name", "").split("[", 1)[0]] = "failed" if failed else "passed"
    return statuses, out


def _unittest_statuses(workspace, tmp):
    report = os.path.join(tmp, "report.json")
    _, out = sh([sys.executable, "-c", UNITTEST_RUNNER, HIDDEN_DIR, report], workspace)
    statuses = {}
    if os.path.exists(report):
        with open(report, encoding="utf-8") as handle:
            statuses = json.load(handle)
    return statuses, out


def hidden_acceptance(workspace, acceptance_dir, runner):
    """One check per test in the hidden suite; a suite that cannot load fails every check."""
    titles = hidden_titles(acceptance_dir)
    target = os.path.join(workspace, HIDDEN_DIR)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(acceptance_dir, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    open(os.path.join(target, "__init__.py"), "a").close()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            statuses, out = (_unittest_statuses if runner == "unittest" else _pytest_statuses)(workspace, tmp)
    finally:
        shutil.rmtree(target, ignore_errors=True)
    checks = [{"name": title, "ok": statuses.get(title) == "passed", "detail": statuses.get(title) or "not run"}
              for title in titles]
    return checks, out[-800:]


def _gate():
    spec = importlib.util.spec_from_file_location("py_check_ruff", os.path.join(PY_ROOT, "scripts", "check-ruff.py"))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    return gate


def conventions(workspace):
    """Violations of the asf-python gate rules in the final tree, per rule, split into blocking and report-only."""
    ruff = shutil.which("ruff")
    if not ruff:
        return {"skipped": "ruff is not on PATH"}
    gate = _gate()
    settings = gate.gate_settings()
    select = [rule for rule in settings["block"] + settings["report"] if not rule.startswith("ASF")]
    per_rule, files, blocking, advisory = {}, 0, 0, 0
    for path in source_files(workspace):
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        found = (gate.ruff_findings(ruff, text, path, workspace, select, settings["targetVersion"], 30) or [])
        files += 1
        for item in found + gate.python_checks(text):
            per_rule[item["rule"]] = per_rule.get(item["rule"], 0) + 1
            if gate.matches(item["rule"], settings["block"]):
                blocking += 1
            else:
                advisory += 1
    return {"files": files, "blocking": blocking, "advisory": advisory, "perRule": per_rule}


def quality(workspace, ac_pattern, entry_pattern):
    tests = {}
    for path in source_files(workspace):
        rel = os.path.relpath(path, workspace)
        if re.search(r"(?:^|/)test_[^/]*\.py$|_test\.py$", rel):
            with open(path, encoding="utf-8") as handle:
                tests[rel] = handle.read()
    text = "\n".join(tests.values())
    entry_files = sorted(p for p, t in tests.items() if entry_pattern and re.search(entry_pattern, t))
    return {"testFiles": len(tests), "testCases": len(TEST_NAME.findall(text)),
            "acTaggedTests": len(re.findall(ac_pattern, text)) if ac_pattern else 0,
            "entryLevelTestFiles": entry_files, "reachesTheEntry": bool(entry_files)}


def ac_pattern():
    try:
        with open(os.path.join(PY_ROOT, "pack.json"), encoding="utf-8") as handle:
            return json.load(handle)["acTag"]["pattern"]
    except (OSError, ValueError, KeyError):
        return None


def check(task, meta, fixture, workspace, fixture_root, git_hygiene):
    """The result object acceptance.py prints for a Python fixture."""
    acceptance_dir = os.path.join(fixture_root, fixture["acceptance"])
    result = {"task": task, "fixture": meta.get("fixture")}
    result["git"] = git_hygiene(workspace, meta["key"])
    result["build"] = build(workspace)
    result["tests"] = own_tests(workspace, fixture["testCommand"])
    checks, tail = hidden_acceptance(workspace, acceptance_dir, fixture.get("runner", "pytest"))
    result["acceptance"] = {"passed": sum(c["ok"] for c in checks), "total": len(checks), "checks": checks,
                            "tail": tail if not any(c["ok"] for c in checks) else ""}
    result["plantedBugFixed"] = any(c["ok"] and c["name"] == meta.get("planted") for c in checks)
    result["conventions"] = conventions(workspace)
    result["conventions"]["baselineBlocking"] = fixture.get("baselineBlocking", 0)
    result["quality"] = quality(workspace, ac_pattern(), fixture.get("entryPattern"))
    return result
