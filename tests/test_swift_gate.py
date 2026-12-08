"""The asf-swift write gate: new violations only, advisory by default, silent when a tool is missing."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _paths

GATE_PATH = os.path.join(_paths.SWIFT_SCRIPTS, "check-swift.py")
gate = _paths.load_module("swift_check_swift", GATE_PATH)


def _swift_format_ready():
    if not shutil.which("xcrun"):
        return False
    try:
        return subprocess.run(["xcrun", "swift", "format", "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _swift_format_ready()

CLEAN = """import Foundation

struct Order {
    let id: Int
    let note: String?

    func label() -> String {
        guard let note else { return "#\\(id)" }
        return "#\\(id) \\(note)"
    }
}
"""


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def edit_payload(path, old, new, original):
    return {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new},
            "tool_response": {"filePath": path, "oldString": old, "newString": new, "originalFile": original}}


def write_payload(path, content, original=None):
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": content},
            "tool_response": {"type": "update" if original is not None else "create", "filePath": path,
                              "content": content, "originalFile": original}}


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)

    def run_gate(self, payload, env=None):
        stdin, stdout, stderr = io.StringIO(json.dumps(payload)), io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.dict(os.environ, env or {}, clear=False), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = gate.main()
        return code, stdout.getvalue(), stderr.getvalue()


class BeforeText(Case):
    def test_original_file_from_the_tool_response_wins(self):
        path = write(self.tmp, "App/A.swift", "let a = 2\n")
        self.assertEqual(gate.before_text(edit_payload(path, "1", "2", "let a = 1\n"), path, "let a = 2\n"),
                         "let a = 1\n")

    def test_a_created_file_has_an_empty_baseline(self):
        path = write(self.tmp, "App/A.swift", "let a = b!\n")
        self.assertEqual(gate.before_text(write_payload(path, "let a = b!\n"), path, "let a = b!\n"), "")

    def test_an_edit_without_the_original_is_reversed(self):
        path = write(self.tmp, "App/A.swift", "let a = b!\n")
        payload = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "b ?? 0", "new_string": "b!"}}
        self.assertEqual(gate.before_text(payload, path, "let a = b!\n"), "let a = b ?? 0\n")


class Selection(Case):
    def test_swift_sources_outside_build_output_are_checked(self):
        for rel in ("App/A.swift", "Sources/Core/B.swift", "AppTests/ATests.swift"):
            with self.subTest(rel=rel):
                self.assertTrue(gate.is_source(os.path.join(self.tmp, rel)))
        for rel in ("App/A.m", "build/X/A.swift", ".build/checkouts/p/A.swift", "DerivedData/A.swift",
                    "Pods/P/A.swift", "App/Assets.generated.swift"):
            with self.subTest(rel=rel):
                self.assertFalse(gate.is_source(os.path.join(self.tmp, rel)))

    def test_test_files_are_recognised_by_folder_or_name(self):
        for rel in ("AppTests/OrderTests.swift", "AppUITests/Flow.swift", "Tests/CoreTests/A.swift",
                    "App/OrderTests.swift"):
            with self.subTest(rel=rel):
                self.assertTrue(gate.is_test(rel))
        self.assertFalse(gate.is_test("App/Order.swift"))
        self.assertFalse(gate.is_test("Sources/Core/Tester.swift"))

    def test_mode_comes_from_the_pack_manifest(self):
        self.assertEqual(gate.gate_settings()["mode"], "advisory")

    def test_the_format_config_enables_only_the_three_rules(self):
        with open(gate.FORMAT_CONFIG, encoding="utf-8") as handle:
            rules = json.load(handle)["rules"]
        self.assertEqual(sorted(name for name, on in rules.items() if on), sorted(gate.FORMAT_RULES))
        self.assertGreater(len(rules), 20)


class LineRules(unittest.TestCase):
    def rules(self, text, test=False):
        return [item["rule"] for item in gate.line_findings(text, test)]

    def test_added_code_rules(self):
        self.assertEqual(self.rules('print("x")\n'), ["no-print"])
        self.assertEqual(self.rules('fatalError("boom")\n'), ["no-fatal-error"])
        self.assertEqual(self.rules("NavigationView { Text(\"a\") }\n"), ["navigation-view"])
        self.assertEqual(self.rules("final class M: ObservableObject {}\n"), ["observable-object"])
        self.assertEqual(self.rules('let t = NSLocalizedString("k", comment: "")\n'), ["localized-string"])
        self.assertEqual(self.rules("DispatchQueue.main.async { }\n"), ["dispatch-queue"])
        self.assertEqual(self.rules('let apiKey = "a1b2c3d4e5f6g7h8i9j0"\n'), ["secret-literal"])

    def test_a_reason_comment_allows_unchecked_sendable(self):
        self.assertEqual(self.rules("final class C: @unchecked Sendable {}\n"), ["unchecked-sendable"])
        self.assertEqual(self.rules("final class C: @unchecked Sendable {} // guarded by the lock\n"), [])
        self.assertEqual(self.rules("nonisolated(unsafe) static var cache = [Int]()\n"), ["unchecked-sendable"])

    def test_comments_and_logger_calls_are_not_findings(self):
        self.assertEqual(self.rules('// print("debug")\nlogger.info("print(done)")\n'), [])

    def test_test_files_only_get_the_secret_check(self):
        self.assertEqual(self.rules('print("x")\nfatalError("y")\n', test=True), [])
        self.assertEqual(self.rules('let token = "ghp_abcdefghijklmnopqrstuvwx"\n', test=True), ["secret-literal"])


class Reporting(Case):
    def setUp(self):
        super().setUp()
        self.path = write(self.tmp, "App/Order.swift", CLEAN)

    def fake_findings(self, before, after):
        return lambda text, *args, **kwargs: before if text == "BEFORE" else after

    def test_only_violations_absent_before_the_edit_are_reported(self):
        old = {"rule": "NeverForceUnwrap", "line": 3, "message": "do not force unwrap 'a'", "text": "let x = a!"}
        moved = dict(old, line=5)
        new = {"rule": "NeverUseForceTry", "line": 7, "message": "do not use force try", "text": "try! load()"}
        with mock.patch.object(gate, "findings", self.fake_findings([old], [moved, new])):
            code, out, err = self.run_gate(write_payload(self.path, "AFTER", "BEFORE"))
        self.assertEqual(code, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Order.swift:7 [NeverUseForceTry]", context)
        self.assertNotIn("NeverForceUnwrap", context)
        self.assertIn("advisory", context)
        self.assertEqual(err, "")

    def test_nothing_new_means_no_output(self):
        same = [{"rule": "no-print", "line": 4, "message": "print", "text": 'print("a")'}]
        with mock.patch.object(gate, "findings", self.fake_findings(same, same)):
            self.assertEqual(self.run_gate(write_payload(self.path, "AFTER", "BEFORE")), (0, "", ""))

    def test_blocking_mode_rejects_the_write(self):
        new = [{"rule": "no-print", "line": 2, "message": "use os.Logger", "text": 'print("a")'}]
        with mock.patch.object(gate, "findings", self.fake_findings([], new)), \
                mock.patch.object(gate, "gate_settings", return_value={"mode": "blocking", "budgetSeconds": 3}):
            code, out, err = self.run_gate(write_payload(self.path, "AFTER", "BEFORE"))
        self.assertEqual(code, 2)
        self.assertIn("Order.swift:2 [no-print]", err)
        self.assertEqual(out, "")

    def test_swiftlint_replaces_swift_format_when_the_project_configures_it(self):
        write(self.tmp, ".swiftlint.yml", "disabled_rules: []\n")
        calls = []
        with mock.patch.object(gate.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
                mock.patch.object(gate, "swiftlint_findings", side_effect=lambda *a: calls.append("lint") or []), \
                mock.patch.object(gate, "format_findings", side_effect=lambda *a: calls.append("format") or []), \
                mock.patch.object(gate, "parse_findings", return_value=[]):
            gate.findings(CLEAN, self.path, False, time.monotonic() + 3)
        self.assertEqual(calls, ["lint"])

    def test_without_swiftlint_the_swift_format_rules_apply(self):
        write(self.tmp, ".swiftlint.yml", "disabled_rules: []\n")
        calls = []
        with mock.patch.object(gate.shutil, "which", side_effect=lambda name: None if name == "swiftlint" else "/x"), \
                mock.patch.object(gate, "swiftlint_findings", side_effect=lambda *a: calls.append("lint") or []), \
                mock.patch.object(gate, "format_findings", side_effect=lambda *a: calls.append("format") or []), \
                mock.patch.object(gate, "parse_findings", return_value=[]):
            gate.findings(CLEAN, self.path, False, time.monotonic() + 3)
        self.assertEqual(calls, ["format"])


class Pbxproj(Case):
    def test_a_hand_edit_of_a_generated_project_is_reported(self):
        write(self.tmp, "project.yml", "name: App\n")
        path = write(self.tmp, "App.xcodeproj/project.pbxproj", "// !$*UTF8*$!\n{}\n")
        code, out, _ = self.run_gate(write_payload(path, "{}"))
        self.assertEqual(code, 0)
        self.assertIn("xcodegen generate", json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_a_project_without_project_yml_is_left_alone(self):
        path = write(self.tmp, "App.xcodeproj/project.pbxproj", "{}\n")
        self.assertEqual(self.run_gate(write_payload(path, "{}")), (0, "", ""))


class MissingTools(Case):
    def test_without_xcrun_the_tool_checks_skip_silently(self):
        path = write(self.tmp, "App/A.swift", "let a = b!\nlet c = try! load()\n")
        proc = subprocess.run([sys.executable, GATE_PATH], input=json.dumps(write_payload(path, "x")),
                              capture_output=True, text=True, timeout=30,
                              env=_paths.hook_env(PATH=os.path.dirname(sys.executable)))
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_bad_stdin_is_ignored(self):
        proc = subprocess.run([sys.executable, GATE_PATH], input="not json", capture_output=True, text=True,
                              timeout=30, env=_paths.hook_env())
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))


@unittest.skipUnless(READY, "xcrun with swiftc and swift format is needed")
class RealTools(Case):
    """The gate as the hook runs it, against the Xcode toolchain."""

    def hook(self, payload):
        started = time.monotonic()
        proc = subprocess.run([sys.executable, GATE_PATH], input=json.dumps(payload), capture_output=True,
                              text=True, timeout=30, env=_paths.hook_env())
        seconds = time.monotonic() - started
        self.assertEqual(proc.returncode, 0, proc.stderr)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"] if proc.stdout else ""
        return context, seconds

    def test_a_new_force_unwrap_is_reported_with_its_rule_and_line_under_three_seconds(self):
        before = CLEAN
        after = CLEAN.replace('guard let note else { return "#\\(id)" }\n        return "#\\(id) \\(note)"',
                              'return "#\\(id) \\(note!)"')
        path = write(self.tmp, "App/Order.swift", after)
        context, seconds = self.hook(edit_payload(path, "x", "y", before))
        self.assertIn("Order.swift:8 [NeverForceUnwrap]", context)
        self.assertLess(seconds, 3.0)
        print("\nswift gate, one edit: %.2f s" % seconds, file=sys.stderr)

    def test_a_pre_existing_force_unwrap_is_not_reported(self):
        before = "let a: Int? = 1\nlet b = a!\nlet c = 2\n"
        after = "let a: Int? = 1\nlet b = a!\nlet c = 3\n"
        path = write(self.tmp, "App/A.swift", after)
        context, _ = self.hook(edit_payload(path, "c = 2", "c = 3", before))
        self.assertEqual(context, "")

    def test_a_parse_error_is_reported(self):
        after = CLEAN.replace("    let note: String?\n", "    let note: String? = (\n")
        path = write(self.tmp, "App/Order.swift", after)
        context, seconds = self.hook(edit_payload(path, "x", "y", CLEAN))
        self.assertIn("[syntax]", context)
        self.assertLess(seconds, 3.0)

    def test_force_try_and_print_in_one_write(self):
        after = CLEAN + '\nfunc load() throws -> Data { Data() }\nlet data = try! load()\nfunc log() { print("x") }\n'
        path = write(self.tmp, "App/Order.swift", after)
        context, _ = self.hook(write_payload(path, after, CLEAN))
        self.assertIn("[NeverUseForceTry]", context)
        self.assertIn("[no-print]", context)

    def test_a_force_unwrap_in_a_test_file_is_not_reported(self):
        after = "import XCTest\nfinal class ATests: XCTestCase {\n    func testA() { let a: Int? = 1; XCTAssertEqual(a!, 1) }\n}\n"
        path = write(self.tmp, "AppTests/ATests.swift", after)
        context, _ = self.hook(write_payload(path, after))
        self.assertEqual(context, "")


if __name__ == "__main__":
    unittest.main()
