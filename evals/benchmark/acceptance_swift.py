#!/usr/bin/env python3
"""Checks on a finished workspace of a Swift fixture (fixtures.json `kind: swift`): the build, the repository's own
unit tests, the hidden XCTest acceptance class the session never saw, violations of the asf-swift gate rules, and
git hygiene. Every test method of the hidden class is one acceptance check.

`layout: package` (SwiftPM): `swift build`; the hidden file is copied into the test target for one
`swift test --filter <class>` and removed afterwards.
`layout: xcodegen` (an iOS app): `xcodegen generate` + `xcodebuild build-for-testing` for the iOS simulator is the
build; the unit-level checks run on macOS in a scratch SwiftPM package built from the app's `core` sources and the
unit-test folder, because a simulator test run is slow and needs simulator services a headless session may lack.
UI tests are not run.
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
SWIFT_ROOT = os.path.join(REPO, "plugins", "asf-swift")
TEST_METHOD = re.compile(r"^\s*func\s+(test\w*)\s*\(", re.MULTILINE)
RESULT = re.compile(r"Test Case '-\[(\w+)\.(\w+) (\w+)\]' (passed|failed|skipped)")
TEST_CASE = re.compile(r"\bfunc\s+test\w*\s*\(|@Test\b")
HARNESS_PLATFORMS = ".macOS(.v14)"
ENV = dict(os.environ, NO_COLOR="1")


def sh(args, cwd, timeout=900):
    try:
        proc = subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        return 124, "timeout: %s" % error
    except OSError as error:
        return 127, str(error)
    return proc.returncode, proc.stdout + proc.stderr


def hidden_names(acceptance_dir):
    """(class name, [test method names]) of the hidden XCTest file."""
    path = sorted(glob.glob(os.path.join(acceptance_dir, "*.swift")))[0]
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    klass = re.search(r"class\s+(\w+)\s*:\s*XCTestCase", text).group(1)
    return klass, TEST_METHOD.findall(text), path


def results(output):
    """{(class, method): status} from XCTest's console lines."""
    return {(m.group(2), m.group(3)): m.group(4) for m in RESULT.finditer(output)}


def checks_from(output, klass, methods):
    statuses = results(output)
    return [{"name": method, "ok": statuses.get((klass, method)) == "passed",
             "detail": statuses.get((klass, method)) or "not run"} for method in methods]


def own_summary(code, output, exclude):
    statuses = {k: v for k, v in results(output).items() if k[0] != exclude}
    passed = sum(1 for v in statuses.values() if v == "passed")
    failed = sum(1 for v in statuses.values() if v == "failed")
    return {"ok": code == 0 and failed == 0 and bool(statuses), "passed": passed, "failed": failed,
            "total": len(statuses), "tail": "" if code == 0 else output[-1200:]}


def harness(core_files, test_files, module, test_module):
    """A scratch SwiftPM package compiling `core_files` as `module` and `test_files` as its tests."""
    root = tempfile.mkdtemp(prefix="asf-swift-harness-")
    for target, files in ((os.path.join("Sources", module), core_files), (os.path.join("Tests", test_module), test_files)):
        os.makedirs(os.path.join(root, target))
        for index, path in enumerate(files):
            shutil.copy(path, os.path.join(root, target, "%02d-%s" % (index, os.path.basename(path))))
    with open(os.path.join(root, "Package.swift"), "w", encoding="utf-8") as handle:
        handle.write("// swift-tools-version:5.9\nimport PackageDescription\n\nlet package = Package(\n"
                     "    name: \"%s\",\n    platforms: [%s],\n    targets: [\n"
                     "        .target(name: \"%s\"),\n"
                     "        .testTarget(name: \"%s\", dependencies: [\"%s\"]),\n    ]\n)\n"
                     % (module, HARNESS_PLATFORMS, module, test_module, module))
    return root


def swift_files(directory):
    return sorted(p for p in glob.glob(os.path.join(directory, "**", "*.swift"), recursive=True))


def check_xcodegen(workspace, fixture, acceptance_dir):
    module, core = fixture["module"], os.path.join(workspace, fixture["core"])
    unit_dir = os.path.join(workspace, fixture["unitTests"])
    klass, methods, hidden_file = hidden_names(acceptance_dir)
    result = {}
    code, out = sh(["xcodegen", "generate", "--quiet"], workspace, timeout=120)
    if code == 0:
        code, out = sh(["xcodebuild", "-project", module + ".xcodeproj", "-scheme", fixture["scheme"], "-destination",
                        "generic/platform=iOS Simulator", "-derivedDataPath", os.path.join(workspace, "build", "acc"),
                        "build-for-testing"], workspace, timeout=1800)
    result["build"] = {"ok": code == 0, "errors": len(re.findall(r"error:", out)), "tail": "" if code == 0 else out[-1500:]}

    roots = []
    try:
        root = harness(swift_files(core), swift_files(unit_dir), module, fixture["unitTests"])
        roots.append(root)
        code, out = sh(["swift", "test"], root)
        result["tests"] = own_summary(code, out, klass)
        root = harness(swift_files(core), [hidden_file], module, fixture["unitTests"])
        roots.append(root)
        code, out = sh(["swift", "test"], root)
        checks = checks_from(out, klass, methods)
        tail = out[-1500:] if not any(c["ok"] for c in checks) else ""
    finally:
        for root in roots:
            shutil.rmtree(root, ignore_errors=True)
    return result, checks, tail


def check_package(workspace, fixture, acceptance_dir):
    klass, methods, hidden_file = hidden_names(acceptance_dir)
    result = {}
    code, out = sh(["swift", "build", "--build-tests"], workspace)
    result["build"] = {"ok": code == 0, "errors": len(re.findall(r"error:", out)), "tail": "" if code == 0 else out[-1500:]}
    code, out = sh(["swift", "test"], workspace)
    result["tests"] = own_summary(code, out, klass)
    target = os.path.join(workspace, fixture["unitTests"], os.path.basename(hidden_file))
    shutil.copy(hidden_file, target)
    try:
        code, out = sh(["swift", "test", "--filter", klass], workspace)
    finally:
        os.remove(target)
    checks = checks_from(out, klass, methods)
    return result, checks, out[-1500:] if not any(c["ok"] for c in checks) else ""


def conventions(workspace):
    """Violations of the asf-swift gate rules in the final tree, counted per rule."""
    spec = importlib.util.spec_from_file_location("swift_check_swift", os.path.join(SWIFT_ROOT, "scripts", "check-swift.py"))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    if not shutil.which("xcrun"):
        return {"skipped": "xcrun is missing"}
    per_rule = {}
    for item in gate.scan(workspace):
        per_rule[item["rule"]] = per_rule.get(item["rule"], 0) + 1
    return {"blocking": sum(per_rule.values()), "advisory": 0, "perRule": per_rule}


def quality(workspace, fixture):
    with open(os.path.join(SWIFT_ROOT, "pack.json"), encoding="utf-8") as handle:
        ac_tag = re.compile(json.load(handle)["acTag"]["pattern"])
    tests = {}
    for path in swift_files(os.path.join(workspace, fixture["unitTests"])):
        with open(path, encoding="utf-8") as handle:
            tests[os.path.relpath(path, workspace)] = handle.read()
    text = "\n".join(tests.values())
    return {"testFiles": len(tests), "testCases": len(TEST_CASE.findall(text)),
            "acTitledTests": len(ac_tag.findall(text))}


def check(task, meta, fixture, workspace, fixture_root, git_hygiene):
    """The result object acceptance.py prints for a Swift fixture."""
    acceptance_dir = os.path.join(fixture_root, fixture["acceptance"])
    result = {"task": task, "fixture": meta.get("fixture"), "layout": fixture["layout"]}
    result["git"] = git_hygiene(workspace, meta["key"])
    run = check_xcodegen if fixture["layout"] == "xcodegen" else check_package
    built, checks, tail = run(workspace, fixture, acceptance_dir)
    result.update(built)
    result["acceptance"] = {"passed": sum(c["ok"] for c in checks), "total": len(checks), "checks": checks,
                            "tail": tail}
    result["plantedBugFixed"] = any(c["ok"] and c["name"] == meta.get("planted") for c in checks)
    result["conventions"] = conventions(workspace)
    result["conventions"]["baselineBlocking"] = fixture.get("baselineBlocking", 0)
    result["quality"] = quality(workspace, fixture)
    return result
