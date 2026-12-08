"""pyrun.py: the asf-python pack's commands — runner choice, syntax build, and gates that report `not run` honestly."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths

PYRUN = os.path.join(_paths.PY_SCRIPTS, "pyrun.py")
pyrun = _paths.load_module("py_pyrun", PYRUN)


def write(root, rel, text=""):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)

    def tools(self, which=(), modules=()):
        """A toolbox that finds only the named executables and importable modules."""
        return pyrun.Tools(self.tmp, which=lambda name: "/bin/" + name if name in which else None,
                           importable=lambda module: module in modules)


class Runner(Case):
    def test_a_plain_project_runs_unittest_discovery_from_its_tests_directory(self):
        write(self.tmp, "tests/test_a.py")
        argv = pyrun.test_argv(self.tools(modules={"pytest"}), [])
        self.assertEqual(argv[1:], ["-m", "unittest", "discover", "-s", "tests", "-t", "."])

    def test_a_project_without_a_tests_directory_discovers_from_the_root(self):
        self.assertEqual(pyrun.test_argv(self.tools(), [])[1:], ["-m", "unittest", "discover", "-s", ".", "-t", "."])

    def test_pytest_runs_where_the_project_configures_it(self):
        for rel, text in (("pytest.ini", "[pytest]\n"), ("conftest.py", ""), ("tests/conftest.py", ""),
                          ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n"),
                          ("setup.cfg", "[tool:pytest]\n"), ("requirements-dev.txt", "pytest>=7\n")):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as tmp:
                write(tmp, rel, text)
                tools = pyrun.Tools(tmp, which=lambda name: None, importable=lambda module: module == "pytest")
                self.assertEqual(pyrun.test_argv(tools, [])[1:], ["-m", "pytest", "-q"])

    def test_configured_but_missing_pytest_is_an_error_not_a_silent_unittest_run(self):
        write(self.tmp, "pytest.ini", "[pytest]\n")
        with self.assertRaises(pyrun.NotRun) as raised:
            pyrun.test_argv(self.tools(), [])
        self.assertIn("pytest", str(raised.exception))

    def test_named_files_are_passed_to_the_runner(self):
        self.assertEqual(pyrun.test_argv(self.tools(), ["tests/test_a.py"])[1:], ["-m", "unittest", "tests/test_a.py"])

    def test_the_project_virtualenv_is_preferred(self):
        venv_python = write(self.tmp, ".venv/bin/python")
        self.assertEqual(self.tools().python, venv_python)
        self.assertEqual(pyrun.Tools(os.path.join(self.tmp, "x")).python, sys.executable)


class Build(Case):
    def test_a_syntax_error_fails_the_build_and_tool_directories_are_skipped(self):
        write(self.tmp, "pkg/ok.py", "x = 1\n")
        write(self.tmp, ".venv/lib/bad.py", "def (:\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pyrun.build(self.tmp), 0)
        write(self.tmp, "pkg/bad.py", "def broken(:\n    pass\n")
        with contextlib.redirect_stdout(out):
            self.assertEqual(pyrun.build(self.tmp), 1)
        self.assertIn("pkg/bad.py:1", out.getvalue())


class Gates(Case):
    def test_coverage_is_not_run_without_diff_cover(self):
        result = pyrun.coverage_diff(self.tools(modules={"coverage"}), "base", self.tmp)
        self.assertEqual(result["coverage"], "not run: diff-cover is not installed")

    def test_coverage_is_not_run_without_a_coverage_tool(self):
        result = pyrun.coverage_diff(self.tools(which={"diff-cover"}), "base", self.tmp)
        self.assertEqual(result["coverage"], "not run: no coverage tool (coverage or pytest-cov)")

    def test_mutation_is_not_run_without_mutmut(self):
        result = pyrun.mutation_diff(self.tools(), "base", self.tmp)
        self.assertEqual(result["mutation"], "not run: no mutation tool (mutmut)")

    def test_uncovered_changed_lines_come_from_the_diff_cover_report(self):
        report = {"src_stats": {"pkg/a.py": {"violation_lines": [4, 9], "percent_covered": 50.0},
                                "pkg/b.py": {"violation_lines": [], "percent_covered": 100.0}}}
        self.assertEqual(pyrun.uncovered_lines(report), [{"file": "pkg/a.py", "line": 4}, {"file": "pkg/a.py", "line": 9}])

    def test_survivors_are_read_from_both_mutmut_result_formats(self):
        two = ("To apply a mutant on disk:\n    mutmut apply <id>\n\n\nSurvived 🙁 (3)\n\n---- pkg/a.py (2) ----\n\n"
               "4-5\n\n---- pkg/b.py (1) ----\n\n9\n\nTimed out ⏰ (1)\n\n---- pkg/a.py (1) ----\n\n7\n")
        self.assertEqual(pyrun.survivors(two), [{"file": "pkg/a.py", "mutant": "4"}, {"file": "pkg/a.py", "mutant": "5"},
                                                {"file": "pkg/b.py", "mutant": "9"}])
        three = "    pkg.a.x_total__mutmut_1: killed\n    pkg.a.x_total__mutmut_2: survived\n    pkg.b.x_f__mutmut_1: no tests\n"
        self.assertEqual(pyrun.survivors(three), [{"file": "pkg.a", "mutant": "pkg.a.x_total__mutmut_2"}])

    def test_the_cli_prints_gate_json_and_writes_it_to_the_out_directory(self):
        out_dir = os.path.join(self.tmp, "out")
        proc = subprocess.run([sys.executable, PYRUN, "mutation-diff", "--base", "HEAD", "--out", out_dir,
                               "--project-dir", self.tmp], capture_output=True, text=True, timeout=60,
                              env=_paths.hook_env(PATH=os.path.join(self.tmp, "no-bin")))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["mutation"].startswith("not run"))
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "mutation-diff.json")))


class RealRuns(Case):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, PYRUN, *args, "--project-dir", self.tmp], capture_output=True,
                              text=True, timeout=120, env=_paths.hook_env())

    def test_a_unittest_project_runs_green(self):
        write(self.tmp, "calc/__init__.py", "def add(a, b):\n    return a + b\n")
        write(self.tmp, "tests/__init__.py")
        write(self.tmp, "tests/test_calc.py", "import unittest\nfrom calc import add\n\n\n"
              "class Add(unittest.TestCase):\n    def test_ac1_adds(self):\n        self.assertEqual(add(2, 3), 5)\n")
        proc = self.run_cli("test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Ran 1 test", proc.stderr)

    @unittest.skipUnless(pyrun.Tools(os.getcwd()).importable("pytest"), "pytest is not installed")
    def test_a_pytest_project_runs_red_when_a_test_fails(self):
        write(self.tmp, "pytest.ini", "[pytest]\nmarkers =\n    ac: acceptance criterion id\n")
        write(self.tmp, "test_x.py", "import pytest\n\n\n@pytest.mark.ac('AC-2')\ndef test_fails():\n    assert 1 == 2\n")
        proc = self.run_cli("test")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("1 failed", proc.stdout)

    def test_lint_without_ruff_is_not_run(self):
        proc = subprocess.run([sys.executable, PYRUN, "lint", "--project-dir", self.tmp], capture_output=True,
                              text=True, timeout=60, env=_paths.hook_env(PATH=os.path.join(self.tmp, "no-bin")))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("not run: ruff is not on PATH", proc.stdout)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not on PATH")
    def test_lint_with_the_pack_rule_set_fails_on_a_bare_except(self):
        write(self.tmp, "pkg/a.py", "try:\n    x = 1\nexcept:\n    x = 2\n")
        proc = self.run_cli("lint")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("E722", proc.stdout)


if __name__ == "__main__":
    unittest.main()
