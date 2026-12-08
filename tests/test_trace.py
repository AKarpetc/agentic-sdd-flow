import json
import os
import subprocess
import sys
import tempfile
import unittest

import _paths

TRACE = os.path.join(_paths.CORE_BIN, "trace.py")
FIXTURES = os.path.join(_paths.REPO_ROOT, "tests", "fixtures", "trace")
with open(os.path.join(_paths.DOTNET_ROOT, "pack.json"), encoding="utf-8") as _pack:
    PACK = json.load(_pack)
TRAIT = PACK["acTag"]["pattern"]
TEST_GLOBS = PACK["testGlobs"]


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def tagged_case(ac):
    return '    [Fact]\n    [Trait("AC", "%s")]\n    public void Case_%s() { }\n' % (ac, ac.replace("-", ""))


class TraceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.tmp.name
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        write(self.repo, "tests/Orders.Tests/OldTests.cs", "class OldTests {\n" + tagged_case("AC-3") + "}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")

    def commit(self, files):
        for rel, text in files.items():
            write(self.repo, rel, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "head")
        return git(self.repo, "rev-parse", "HEAD")

    def trace(self, spec, *extra, tests=TEST_GLOBS):
        cmd = [sys.executable, TRACE, "--spec", os.path.join(FIXTURES, spec), "--project-dir", self.repo, *extra]
        if tests:
            cmd += ["--tests", *tests]
        return subprocess.run(cmd, capture_output=True, text=True)

    def diff_trace(self, spec, head, **kwargs):
        return self.trace(spec, "--diff", "%s..%s" % (self.base, head), "--pattern", TRAIT, **kwargs)


class DiffMode(TraceCase):
    def test_every_criterion_tagged_in_added_test_lines_passes_silently(self):
        head = self.commit({"tests/Orders.Tests/CancelTests.cs":
                            "class CancelTests {\n" + tagged_case("AC-1") + tagged_case("AC-2") + tagged_case("AC-3") + "}\n"})
        proc = self.diff_trace("spec-list.md", head)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)

    def test_a_criterion_without_a_tagged_test_is_printed_and_fails(self):
        head = self.commit({"tests/Orders.Tests/CancelTests.cs":
                            "class CancelTests {\n" + tagged_case("AC-1") + tagged_case("AC-2") + "}\n"})
        proc = self.diff_trace("spec-list.md", head)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.splitlines(), ["AC-3 has no test"])

    def test_tags_outside_test_files_do_not_count(self):
        head = self.commit({"src/Orders/Cancel.cs": "// " + tagged_case("AC-1"),
                            "tests/Orders.Tests/CancelTests.cs": tagged_case("AC-2") + tagged_case("AC-3")})
        proc = self.diff_trace("spec-list.md", head)
        self.assertEqual(proc.stdout.splitlines(), ["AC-1 has no test"])

    def test_without_test_globs_every_changed_file_counts(self):
        head = self.commit({"src/Orders/Cancel.cs": tagged_case("AC-1") + tagged_case("AC-2") + tagged_case("AC-3")})
        proc = self.diff_trace("spec-list.md", head, tests=None)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_criteria_come_from_table_rows_of_the_section(self):
        head = self.commit({"tests/Orders.Tests/TotalTests.cs": tagged_case("AC-1")})
        proc = self.diff_trace("spec-table.md", head)
        self.assertEqual(proc.stdout.splitlines(), ["AC-2 has no test"])

    def test_without_a_section_ids_are_taken_from_anywhere(self):
        head = self.commit({"tests/Orders.Tests/ArchiveTests.cs": tagged_case("AC-2")})
        proc = self.diff_trace("spec-anywhere.md", head)
        self.assertEqual(proc.stdout.splitlines(), ["AC-1 has no test"])

    def test_a_spec_without_ids_is_an_error(self):
        head = self.commit({"tests/Orders.Tests/ArchiveTests.cs": tagged_case("AC-1")})
        proc = self.diff_trace("spec-no-ids.md", head)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no AC-", proc.stderr)

    def test_test_paths_with_spaces_or_non_ascii_names_are_read(self):
        head = self.commit({"tests/My Orders.Tests/CancelTests.cs": tagged_case("AC-1"),
                            "tests/Orders.Tests/Caf\u00e9Tests.cs": tagged_case("AC-2"),
                            'tests/Orders.Tests/Odd"Tests.cs': tagged_case("AC-3")})
        proc = self.diff_trace("spec-list.md", head, tests=["tests/**/*Tests.cs"])
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)

    def test_a_bad_diff_range_is_an_error(self):
        proc = self.trace("spec-list.md", "--diff", "nope..HEAD")
        self.assertEqual(proc.returncode, 2)


class ProcessCriteria(TraceCase):
    """A criterion marked `(process)` is a rule of the run, not a behaviour a test can carry."""

    def test_process_criteria_need_no_test_and_are_listed_on_stderr(self):
        head = self.commit({"tests/Orders.Tests/CancelTests.cs": tagged_case("AC-1") + tagged_case("AC-2")})
        proc = self.diff_trace("spec-process.md", head)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
        self.assertIn("AC-3", proc.stderr)
        self.assertIn("AC-4", proc.stderr)
        self.assertIn("process", proc.stderr)

    def test_a_real_criterion_next_to_process_ones_still_needs_its_test(self):
        head = self.commit({"tests/Orders.Tests/CancelTests.cs": tagged_case("AC-1")})
        proc = self.diff_trace("spec-process.md", head)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.splitlines(), ["AC-2 has no test"])

    def test_no_plan_task_has_to_reference_a_process_criterion(self):
        proc = self.trace("spec-process.md", "--plan", os.path.join(FIXTURES, "plan.md"), tests=None)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)


class PythonTags(TraceCase):
    """asf-python tags a test by marker or by method name; both normalise to the spec's `AC-n`."""

    def test_marker_and_method_name_ids_cover_the_spec(self):
        with open(os.path.join(_paths.PY_ROOT, "pack.json"), encoding="utf-8") as handle:
            pack = json.load(handle)
        head = self.commit({"tests/test_cancel.py":
                            "import pytest\n\n\n@pytest.mark.ac(\"AC-1\")\ndef test_pending_is_cancelled():\n    pass\n\n\n"
                            "def test_ac2_shipped_is_a_conflict():\n    pass\n"})
        proc = self.trace("spec-list.md", "--diff", "%s..%s" % (self.base, head), "--pattern", pack["acTag"]["pattern"],
                          tests=pack["testGlobs"])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["AC-3 has no test"])


class PlanMode(TraceCase):
    def test_criteria_no_task_references_are_printed(self):
        proc = self.trace("spec-list.md", "--plan", os.path.join(FIXTURES, "plan.md"), tests=None)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.splitlines(), ["AC-3 is not referenced by any task"])

    def test_a_plan_covering_every_criterion_passes(self):
        proc = self.trace("spec-table.md", "--plan", os.path.join(FIXTURES, "plan.md"), tests=None)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))


class SwiftTags(TraceCase):
    """asf-swift test names carry `AC3` (XCTest) or `AC-3` (Swift Testing); both count as `AC-3`."""

    def test_xctest_names_and_swift_testing_titles_cover_the_criteria(self):
        with open(os.path.join(_paths.SWIFT_ROOT, "pack.json"), encoding="utf-8") as handle:
            swift = json.load(handle)
        head = self.commit({"OrdersTests/CancelTests.swift":
                            "final class CancelTests: XCTestCase {\n"
                            "    func test_AC1_cancelsAPendingOrder() {}\n"
                            "    func testAC2RefusesAShippedOrder() {}\n}\n",
                            "Tests/CoreTests/RefundTests.swift": '@Test("AC-3: refunds the total") func ac3() {}\n'})
        proc = self.trace("spec-list.md", "--diff", "%s..%s" % (self.base, head), "--pattern",
                          swift["acTag"]["pattern"], tests=swift["testGlobs"])
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
