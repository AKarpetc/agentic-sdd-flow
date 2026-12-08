"""asf-swift helper scripts: project settings for the ios-* skills, the command dispatcher and changed-line coverage."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths

SWIFT = _paths.SWIFT_ROOT
SKILLS = os.path.join(SWIFT, "skills")
CMD = os.path.join(_paths.SWIFT_SCRIPTS, "swift-cmd.sh")
ios_config = _paths.load_module("swift_ios_config", os.path.join(SKILLS, "ios-build", "scripts", "ios_config.py"))
coverage = _paths.load_module("swift_coverage_diff", os.path.join(_paths.SWIFT_SCRIPTS, "coverage_diff.py"))

SPEC = """name: Notes
options:
  bundleIdPrefix: com.example
  deploymentTarget:
    iOS: "17.0"
targets:
  NotesWidget:
    type: app-extension
    platform: iOS
  Notes:
    type: application
    platform: iOS
    sources: [Notes]
    settings:
      base:
        PRODUCT_BUNDLE_IDENTIFIER: com.example.notes.app # the shipping id
  NotesTests:
    type: bundle.unit-test
    platform: iOS
    dependencies:
      - target: Notes
  NotesUITests:
    type: bundle.ui-testing
    platform: iOS
"""


def write(root, rel, text=""):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def git(root, *args):
    return subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)


class IosConfig(Case):
    def app(self):
        write(self.tmp, "project.yml", SPEC)
        os.makedirs(os.path.join(self.tmp, "Notes.xcodeproj"))

    def test_project_yml_names_the_project_scheme_bundle_and_test_targets(self):
        self.app()
        found = ios_config.from_project_yml(os.path.join(self.tmp, "project.yml"))
        self.assertEqual(found, {"project": os.path.join(self.tmp, "Notes.xcodeproj"), "min_ios": "17.0",
                                 "scheme": "Notes", "bundle_id": "com.example.notes.app",
                                 "unit_tests": "NotesTests", "ui_tests": "NotesUITests"})

    def test_a_target_without_a_bundle_id_takes_the_prefix(self):
        write(self.tmp, "project.yml", "name: A\noptions:\n  bundleIdPrefix: org.sample\ntargets:\n"
                                       "  Reader:\n    type: application\n    platform: iOS\n")
        self.assertEqual(ios_config.from_project_yml(os.path.join(self.tmp, "project.yml"))["bundle_id"],
                         "org.sample.Reader")

    def test_a_project_resolves_from_project_yml_without_xcodebuild(self):
        self.app()
        with mock.patch.object(ios_config, "run", side_effect=AssertionError("no xcodebuild needed")):
            cfg, discovered = ios_config.resolve(self.tmp, env={})
        self.assertEqual(cfg["scheme"], "Notes")
        self.assertEqual(cfg["derived_data"], os.path.join(self.tmp, "build", "DerivedData"))
        self.assertEqual(cfg["test_flags"], "-parallel-testing-enabled NO")
        self.assertEqual(cfg["log_subsystem"], "com.example.notes.app")
        self.assertIn("scheme", discovered)

    def test_the_json_config_beats_claude_md_which_beats_project_yml(self):
        self.app()
        write(self.tmp, "CLAUDE.md", "# App\n\n## iOS\n\n- scheme: `FromDoc`\n- bundle_id: `com.example.doc`\n\n## Other\n- scheme: x\n")
        write(self.tmp, ".claude/asf-swift.json", json.dumps({"scheme": "FromJson", "derived_data": "dd"}))
        cfg, discovered = ios_config.resolve(self.tmp, env={})
        self.assertEqual(cfg["scheme"], "FromJson")
        self.assertEqual(cfg["bundle_id"], "com.example.doc")
        self.assertEqual(cfg["derived_data"], os.path.join(self.tmp, "dd"))
        self.assertEqual(cfg["unit_tests"], "NotesTests")
        self.assertNotIn("scheme", discovered)

    def test_the_environment_overrides_the_simulator_and_derived_data(self):
        self.app()
        cfg, _ = ios_config.resolve(self.tmp, env={"SIMULATOR": "iPad Air", "DERIVED_DATA": "/tmp/dd"})
        self.assertEqual((cfg["simulator"], cfg["derived_data"]), ("iPad Air", "/tmp/dd"))

    def test_without_a_name_the_newest_iphone_on_a_runtime_above_the_floor_is_picked(self):
        devices = {
            "com.apple.CoreSimulator.SimRuntime.iOS-16-4": [{"name": "iPhone 14", "udid": "A"}],
            "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [{"name": "iPad Pro", "udid": "B"},
                                                            {"name": "iPhone 16", "udid": "C"},
                                                            {"name": "iPhone 16 Pro", "udid": "D"}],
            "com.apple.CoreSimulator.SimRuntime.watchOS-11-0": [{"name": "iPhone 99", "udid": "E"}],
        }
        self.assertEqual(ios_config.simulator_udid("", "17.0", devices), ("D", "iPhone 16 Pro"))
        self.assertEqual(ios_config.simulator_udid("iPhone 14", "16.0", devices), ("A", "iPhone 14"))
        self.assertEqual(ios_config.simulator_udid("iPhone 16 (iOS 18.2)", "17.0", devices), ("C", "iPhone 16"))
        self.assertEqual(ios_config.simulator_udid("iPhone 14", "17.0", devices)[0], "")


class SkillsAreGeneric(unittest.TestCase):
    NAMES = ("ios-build", "ios-run", "ios-debug", "ios-e2e", "ios-screenshots")

    def files(self):
        for name in self.NAMES:
            for directory, _, filenames in os.walk(os.path.join(SKILLS, name)):
                if "__pycache__" in directory:
                    continue
                for filename in filenames:
                    yield os.path.join(directory, filename)

    def test_the_five_ios_skills_ship_without_the_project_ones(self):
        for name in self.NAMES:
            self.assertTrue(os.path.isfile(os.path.join(SKILLS, name, "SKILL.md")), name)
        self.assertFalse(os.path.exists(os.path.join(SKILLS, "ios-app-scenarios")))
        self.assertFalse(os.path.exists(os.path.join(SKILLS, "check-apple-accounts")))

    def test_no_absolute_paths_or_signing_secrets(self):
        for path in self.files():
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            with self.subTest(file=os.path.relpath(path, SWIFT)):
                self.assertNotRegex(text, r"/Users/|/home/|~/(?!Library/Logs)")
                self.assertNotRegex(text, r"ASC_KEY|DEVELOPMENT_TEAM\s*[:=]\s*\w|portfolio")

    def test_every_script_a_skill_names_is_shipped_and_executable(self):
        for name in self.NAMES:
            with open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8") as handle:
                text = handle.read()
            for rel in re.findall(r"<asf-swift root>/([\w./-]+\.(?:sh|py))", text):
                with self.subTest(skill=name, script=rel):
                    path = os.path.join(SWIFT, rel)
                    self.assertTrue(os.path.isfile(path), rel)
                    self.assertTrue(os.access(path, os.X_OK) or rel.endswith(".py"), rel)

    def test_scripts_find_each_other_relative_to_the_plugin(self):
        for path in self.files():
            if path.endswith(".sh"):
                with self.subTest(script=os.path.relpath(path, SWIFT)):
                    proc = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)


class CoverageDiff(Case):
    def setUp(self):
        super().setUp()
        git(self.tmp, "init", "-q", "-b", "main")
        write(self.tmp, "Sources/Core/Price.swift", "struct Price {\n    let cents: Int\n}\n")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "base")
        self.base = git(self.tmp, "rev-parse", "HEAD")
        write(self.tmp, "Sources/Core/Price.swift",
              "struct Price {\n    let cents: Int\n    var isFree: Bool { cents == 0 }\n"
              "    func doubled() -> Price {\n        Price(cents: cents * 2)\n    }\n}\n")
        write(self.tmp, "Tests/CoreTests/PriceTests.swift", "import XCTest\n")

    def lcov(self, hits):
        lines = ["SF:%s" % os.path.join(self.tmp, "Sources/Core/Price.swift")]
        lines += ["DA:%d,%d" % item for item in hits] + ["end_of_record"]
        return write(self.tmp, "cov.lcov", "\n".join(lines) + "\n")

    def run_diff(self, *source):
        out = subprocess.run([sys.executable, os.path.join(_paths.SWIFT_SCRIPTS, "coverage_diff.py"), "--repo",
                              self.tmp, "--base", self.base, *source], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_changed_lines_skip_test_files(self):
        self.assertEqual(coverage.changed_lines(self.tmp, self.base), {"Sources/Core/Price.swift": [3, 4, 5, 6]})

    def test_a_changed_line_that_never_ran_fails(self):
        result = self.run_diff("--lcov", self.lcov([(3, 4), (4, 0), (5, 0)]))
        self.assertEqual(result["coverage"], "fail")
        self.assertEqual(result["uncovered"], [{"file": "Sources/Core/Price.swift", "line": 4},
                                               {"file": "Sources/Core/Price.swift", "line": 5}])
        self.assertEqual(result["files"][0]["executable"], 3)

    def test_every_changed_line_run_passes(self):
        self.assertEqual(self.run_diff("--lcov", self.lcov([(3, 1), (4, 2), (5, 2)]))["coverage"], "pass")

    def test_data_without_the_changed_files_is_not_run(self):
        path = write(self.tmp, "other.lcov", "SF:/elsewhere/Other.swift\nDA:1,1\nend_of_record\n")
        result = self.run_diff("--lcov", path)
        self.assertEqual(result["coverage"], "not run")

    def test_an_xcresult_is_read_through_xccov(self):
        source = os.path.join(self.tmp, "Sources/Core/Price.swift")
        per_file = {source: [{"line": 3, "isExecutable": True, "executionCount": 2},
                             {"line": 4, "isExecutable": True, "executionCount": 0},
                             {"line": 6, "isExecutable": False}]}

        def fake(*args):
            return source + "\n" if "--file-list" in args else json.dumps(per_file)

        with mock.patch.object(coverage, "xccov", side_effect=fake):
            hits = coverage.xcresult_hits("x.xcresult", {"Sources/Core/Price.swift": [3, 4]})
        self.assertEqual(hits, {source: {3: 2, 4: 0}})
        result = coverage.report({"Sources/Core/Price.swift": [3, 4, 6]}, hits)
        self.assertEqual(result["uncovered"], [{"file": "Sources/Core/Price.swift", "line": 4}])


class SwiftCmd(Case):
    def run_cmd(self, *args, path="/usr/bin:/bin"):
        return subprocess.run(["bash", CMD, *args], capture_output=True, text=True, timeout=60,
                              env=_paths.hook_env(PATH=path))

    def test_a_directory_without_a_swift_project_is_refused(self):
        proc = self.run_cmd("build", self.tmp)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no project.yml", proc.stderr)

    def test_mutation_without_muter_is_reported_as_not_run(self):
        write(self.tmp, "Package.swift", "// swift-tools-version:5.9\n")
        proc = self.run_cmd("mutation", self.tmp, "--base", "HEAD")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["mutation"], "not run")
        self.assertIn("muter is not installed", result["reason"])

    def test_lint_scans_the_project_with_the_gate_rules(self):
        write(self.tmp, "Package.swift", "// swift-tools-version:5.9\n")
        write(self.tmp, "Sources/Core/Log.swift", 'func log() { print("x") }\n')
        write(self.tmp, ".build/checkouts/Dep/Sources/D.swift", 'func d() { print("y") }\n')
        proc = self.run_cmd("lint", self.tmp, path=os.path.dirname(sys.executable) + ":/usr/bin:/bin")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.splitlines(), ["Sources/Core/Log.swift:1 [no-print] log through os.Logger, not print"])


@unittest.skipUnless(shutil.which("swift") and shutil.which("xcrun"), "a Swift toolchain is needed")
class RealPackageCoverage(Case):
    def test_package_coverage_reports_the_changed_line_no_test_runs(self):
        write(self.tmp, "Package.swift", "// swift-tools-version:5.9\nimport PackageDescription\n"
              'let package = Package(name: "Calc", targets: [.target(name: "Calc"), '
              '.testTarget(name: "CalcTests", dependencies: ["Calc"])])\n')
        write(self.tmp, "Sources/Calc/Calc.swift", "public func twice(_ x: Int) -> Int { x * 2 }\n")
        write(self.tmp, "Tests/CalcTests/CalcTests.swift",
              "import XCTest\n@testable import Calc\nfinal class CalcTests: XCTestCase {\n"
              "    func testTwice() { XCTAssertEqual(twice(2), 4) }\n}\n")
        git(self.tmp, "init", "-q", "-b", "main")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "base")
        write(self.tmp, "Sources/Calc/Calc.swift",
              "public func twice(_ x: Int) -> Int { x * 2 }\n\npublic func thrice(_ x: Int) -> Int {\n    x * 3\n}\n")
        proc = subprocess.run(["bash", CMD, "coverage", self.tmp, "--base", "HEAD", "--out",
                               os.path.join(self.tmp, "out")], capture_output=True, text=True, timeout=600)
        result = json.loads(proc.stdout)
        self.assertEqual(result["coverage"], "fail", proc.stderr[-2000:])
        self.assertIn({"file": "Sources/Calc/Calc.swift", "line": 4}, result["uncovered"])


if __name__ == "__main__":
    unittest.main()
