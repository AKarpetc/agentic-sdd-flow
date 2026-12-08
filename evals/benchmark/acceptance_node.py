#!/usr/bin/env python3
"""Checks on a finished workspace of a Node fixture (fixtures.json `kind: node`): the type check, the
repository's own Vitest suite, the hidden acceptance suite the session never saw, lint violations against the
asf-typescript baseline, and git hygiene.

The hidden suite (`<fixture>/acceptance/`) is copied into the workspace as `acceptance-hidden/` only for its
run and removed afterwards; every `it(...)` title in it is one acceptance check.
"""

import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TS_SCRIPTS = os.path.join(REPO, "plugins", "asf-typescript", "scripts")
HIDDEN_DIR = "acceptance-hidden"
TITLE = re.compile(r"""\bit\(\s*(['"])(.+?)\1\s*,""")
TEST_CASE = re.compile(r"\b(?:it|test)(?:\.\w+)*\(\s*['\"`]")
AC_TITLE = re.compile(r"\b(?:it|test)(?:\.\w+)*\(\s*['\"`]AC-\d+")
ENV = dict(os.environ, CI="1", NO_COLOR="1", FORCE_COLOR="0")


def sh(args, cwd, timeout=600):
    try:
        proc = subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        return 124, "timeout: %s" % error
    return proc.returncode, proc.stdout + proc.stderr


def install(workspace):
    """`npm ci` when the workspace has no node_modules (the runner installs before the session)."""
    if os.path.isdir(os.path.join(workspace, "node_modules")):
        return {"ok": True, "ran": False}
    code, out = sh(["npm", "ci", "--no-audit", "--no-fund", "--loglevel=error"], workspace, timeout=900)
    return {"ok": code == 0, "ran": True, "tail": out[-800:]}


def hidden_titles(acceptance_dir):
    titles = []
    for path in sorted(glob.glob(os.path.join(acceptance_dir, "*.test.*"))):
        with open(path, encoding="utf-8") as handle:
            titles += [match.group(2) for match in TITLE.finditer(handle.read())]
    return titles


def vitest_json(workspace, extra_args, timeout=600):
    """Runs `vitest run` with the JSON reporter; returns (exit code, parsed report or None, output tail)."""
    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "report.json")
        code, out = sh(["npx", "--no-install", "vitest", "run", *extra_args, "--reporter=json",
                        "--outputFile=" + report], workspace, timeout=timeout)
        data = None
        if os.path.exists(report):
            try:
                with open(report, encoding="utf-8") as handle:
                    data = json.load(handle)
            except ValueError:
                data = None
    return code, data, out[-800:]


def assertion_results(data):
    results = {}
    for suite in (data or {}).get("testResults", []):
        for assertion in suite.get("assertionResults", []):
            results[assertion.get("title")] = assertion.get("status")
    return results


def typecheck(workspace):
    code, out = sh(["npm", "run", "typecheck", "--if-present"], workspace, timeout=600)
    return {"ok": code == 0, "errors": len(re.findall(r"error TS\d+", out)), "tail": out[-1200:]}


def own_tests(workspace):
    code, data, tail = vitest_json(workspace, [])
    if not data:
        return {"ok": False, "passed": 0, "failed": 0, "total": 0, "tail": tail}
    return {"ok": code == 0, "passed": data.get("numPassedTests", 0), "failed": data.get("numFailedTests", 0),
            "total": data.get("numTotalTests", 0), "tail": tail}


def hidden_acceptance(workspace, acceptance_dir):
    """One check per `it(...)` title of the hidden suite; a suite that cannot load fails every check."""
    titles = hidden_titles(acceptance_dir)
    target = os.path.join(workspace, HIDDEN_DIR)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(acceptance_dir, target)
    try:
        _, data, tail = vitest_json(workspace, ["--config", os.path.join(HIDDEN_DIR, "vitest.config.ts")])
    finally:
        shutil.rmtree(target, ignore_errors=True)
    statuses = assertion_results(data)
    checks = [{"name": title, "ok": statuses.get(title) == "passed",
               "detail": statuses.get(title) or "not run"} for title in titles]
    return checks, tail


def conventions(workspace):
    """Violations of the pack's ESLint baseline in the final tree, counted per rule."""
    spec = importlib.util.spec_from_file_location("ts_check_lint", os.path.join(TS_SCRIPTS, "check-lint.py"))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    node = shutil.which("node")
    cache = gate.ts_toolchain.cache_dir()
    if not node or not gate.ts_toolchain.is_ready(cache):
        return {"skipped": "node or the asf-typescript ESLint cache is missing (ts_toolchain.py install)"}
    per_rule, files = {}, 0
    for path in sorted(glob.glob(os.path.join(workspace, "**", "*"), recursive=True)):
        rel = os.path.relpath(path, workspace)
        if not os.path.isfile(path) or not gate.is_source(rel) or rel.startswith((HIDDEN_DIR, "node_modules")):
            continue
        with open(path, encoding="utf-8") as handle:
            result = gate.lint(node, cache, "pack", workspace, path, None, handle.read(), 30)
        files += 1
        for item in (result or {}).get("after", []):
            per_rule[item["rule"]] = per_rule.get(item["rule"], 0) + 1
    return {"files": files, "blocking": sum(per_rule.values()), "advisory": 0, "perRule": per_rule}


def quality(workspace):
    tests = {}
    for pattern in ("**/*.test.ts", "**/*.test.tsx", "**/*.test.js", "**/*.test.jsx"):
        for path in glob.glob(os.path.join(workspace, pattern), recursive=True):
            rel = os.path.relpath(path, workspace)
            if not rel.startswith(("node_modules", HIDDEN_DIR)):
                with open(path, encoding="utf-8") as handle:
                    tests[rel] = handle.read()
    text = "\n".join(tests.values())
    entry_files = [p for p, t in tests.items() if re.search(r"createApp\(|\.request\(|render\(", t)]
    return {"testFiles": len(tests), "testCases": len(TEST_CASE.findall(text)),
            "acTitledTests": len(AC_TITLE.findall(text)), "entryLevelTestFiles": sorted(entry_files),
            "reachesTheEntry": bool(entry_files)}


def check(task, meta, fixture, workspace, fixture_root, git_hygiene):
    """The result object acceptance.py prints for a Node fixture."""
    acceptance_dir = os.path.join(fixture_root, fixture["acceptance"])
    result = {"task": task, "fixture": meta.get("fixture"), "install": install(workspace)}
    result["git"] = git_hygiene(workspace, meta["key"])
    result["build"] = typecheck(workspace)
    result["tests"] = own_tests(workspace)
    checks, tail = hidden_acceptance(workspace, acceptance_dir)
    result["acceptance"] = {"passed": sum(c["ok"] for c in checks), "total": len(checks), "checks": checks,
                            "tail": tail if not any(c["ok"] for c in checks) else ""}
    result["plantedBugFixed"] = any(c["ok"] and c["name"] == meta.get("planted") for c in checks)
    result["conventions"] = conventions(workspace)
    result["conventions"]["baselineBlocking"] = fixture.get("baselineBlocking", 0)
    result["quality"] = quality(workspace)
    return result
