"""The asf-python write gate: new ruff violations only, advisory by default, report-only rules apart, silent without ruff."""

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

GATE_PATH = os.path.join(_paths.PY_SCRIPTS, "check-ruff.py")
gate = _paths.load_module("py_check_ruff", GATE_PATH)
RUFF = shutil.which("ruff")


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
        path = write(self.tmp, "pkg/a.py", "a = 2\n")
        self.assertEqual(gate.before_text(edit_payload(path, "1", "2", "a = 1\n"), path, "a = 2\n"), "a = 1\n")

    def test_a_created_file_has_an_empty_baseline(self):
        path = write(self.tmp, "pkg/a.py", "a = 1\n")
        self.assertEqual(gate.before_text(write_payload(path, "a = 1\n"), path, "a = 1\n"), "")

    def test_an_edit_without_the_original_is_reversed(self):
        path = write(self.tmp, "pkg/a.py", "except:\n")
        payload = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "except ValueError:",
                                                       "new_string": "except:"}}
        self.assertEqual(gate.before_text(payload, path, "except:\n"), "except ValueError:\n")


class Selection(Case):
    def test_only_python_sources_outside_tool_directories_are_checked(self):
        for rel in ("pkg/a.py", "pkg/a.pyi", "tools/run.py"):
            with self.subTest(rel=rel):
                self.assertTrue(gate.is_source(os.path.join(self.tmp, rel)))
        for rel in ("pkg/a.ts", ".venv/lib/x.py", "venv/x.py", "build/lib/a.py", "pkg/__pycache__/a.py",
                    "lib/site-packages/x.py", "x.egg-info/a.py"):
            with self.subTest(rel=rel):
                self.assertFalse(gate.is_source(os.path.join(self.tmp, rel)))

    def test_rule_prefixes_match_whole_rule_families(self):
        block = ["E9", "F", "B", "E722", "S110", "S112", "S602", "ASF100"]
        for code in ("F401", "F821", "E999", "E902", "E722", "B006", "S110", "S602", "ASF100"):
            with self.subTest(code=code):
                self.assertTrue(gate.matches(code, block))
        for code in ("FBT001", "FURB101", "E501", "E741", "S603", "BLE001", "DTZ005", "UP006", "ASF101"):
            with self.subTest(code=code):
                self.assertFalse(gate.matches(code, block))

    def test_target_version_comes_from_requires_python(self):
        self.assertEqual(gate.target_version(self.tmp, "py39"), "py39")
        write(self.tmp, "pyproject.toml", '[project]\nname = "x"\nrequires-python = ">=3.11"\n')
        self.assertEqual(gate.target_version(self.tmp, "py39"), "py311")
        write(self.tmp, "pyproject.toml", "[project]\nrequires-python = '~=3.10.2'\n")
        self.assertEqual(gate.target_version(self.tmp, "py39"), "py310")

    def test_the_project_ruff_config_is_found_without_a_toml_parser(self):
        self.assertFalse(gate.project_ruff_config(self.tmp))
        write(self.tmp, "pyproject.toml", "[project]\nname = 'x'\n[tool.pytest.ini_options]\n")
        self.assertFalse(gate.project_ruff_config(self.tmp))
        write(self.tmp, "pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff.lint]\nselect = ['E']\n")
        self.assertTrue(gate.project_ruff_config(self.tmp))
        os.remove(os.path.join(self.tmp, "pyproject.toml"))
        write(self.tmp, "ruff.toml", "line-length = 100\n")
        self.assertTrue(gate.project_ruff_config(self.tmp))
        with open(GATE_PATH, encoding="utf-8") as handle:
            self.assertNotIn("tomllib", handle.read())

    def test_mode_and_rule_sets_come_from_the_pack_manifest(self):
        settings = gate.gate_settings()
        self.assertEqual(settings["mode"], "advisory")
        self.assertIn("E722", settings["block"])
        self.assertIn("DTZ", settings["report"])


class TimeoutCheck(unittest.TestCase):
    def found(self, source):
        return [(item["rule"], item["line"], item["message"]) for item in gate.python_checks(source)]

    def test_calls_without_a_timeout_are_found(self):
        source = ("import requests\nimport subprocess\nfrom urllib.request import urlopen\n"
                  "from subprocess import check_output as co\n"
                  "requests.get(url)\n"
                  "subprocess.run(['ls'], check=True)\n"
                  "urlopen(url)\n"
                  "co(['git', 'status'])\n")
        self.assertEqual([(rule, line) for rule, line, _ in self.found(source)],
                         [("ASF100", 5), ("ASF100", 6), ("ASF100", 7), ("ASF100", 8)])
        self.assertIn("`requests.get` call without `timeout=`", self.found(source)[0][2])

    def test_a_timeout_keyword_positional_or_kwargs_satisfies_the_check(self):
        source = ("import requests, subprocess, urllib.request\n"
                  "requests.post(url, json=body, timeout=5)\n"
                  "subprocess.run(argv, timeout=30, check=True)\n"
                  "urllib.request.urlopen(url, None, 10)\n"
                  "requests.get(url, **options)\n"
                  "subprocess.Popen(argv)\n"
                  "session.get(url)\n")
        self.assertEqual(self.found(source), [])

    def test_an_unparsable_file_yields_no_python_findings(self):
        self.assertEqual(self.found("def broken(:\n    requests.get(url)\n"), [])

    def test_type_ignore_without_a_code_is_report_only(self):
        found = self.found("x = f()  # type: ignore\ny = g()  # type: ignore[attr-defined]\n")
        self.assertEqual([(rule, line) for rule, line, _ in found], [("ASF101", 1)])


class Reporting(Case):
    def setUp(self):
        super().setUp()
        write(self.tmp, "pyproject.toml", "[project]\nname = 'x'\n")
        self.path = write(self.tmp, "pkg/handler.py", "x = 1\n")

    def run_gate(self, payload, env=None):
        with mock.patch.object(gate.shutil, "which", return_value="/usr/bin/ruff"):
            return super().run_gate(payload, env)

    def fake(self, before, after):
        return lambda ruff, text, *args, **kwargs: list(before if text == "BEFORE" else after)

    def payload(self):
        return write_payload(self.path, "AFTER", "BEFORE")

    def run_with(self, before, after, mode="advisory"):
        settings = dict(gate.gate_settings(), mode=mode)
        with mock.patch.object(gate, "ruff_findings", self.fake(before, after)), \
                mock.patch.object(gate, "read_after", return_value="AFTER"), \
                mock.patch.object(gate, "gate_settings", return_value=settings):
            return self.run_gate(self.payload())

    def test_only_violations_absent_before_the_edit_are_reported(self):
        old = {"rule": "E722", "line": 4, "message": "Do not use bare `except`"}
        new = {"rule": "F821", "line": 9, "message": "Undefined name `y`"}
        code, out, err = self.run_with([old], [dict(old, line=6), new])
        self.assertEqual((code, err), (0, ""))
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("handler.py:9 [F821]", context)
        self.assertNotIn("E722", context)
        self.assertIn("advisory", context)

    def test_nothing_new_means_no_output(self):
        same = [{"rule": "E722", "line": 4, "message": "Do not use bare `except`"}]
        self.assertEqual(self.run_with(same, same), (0, "", ""))

    def test_blocking_mode_rejects_a_new_blocking_violation_and_lists_report_only_apart(self):
        new = [{"rule": "S110", "line": 3, "message": "`try`-`except`-`pass` detected"},
               {"rule": "DTZ005", "line": 7, "message": "`datetime.datetime.now()` called without a `tz` argument"}]
        code, out, err = self.run_with([], new, mode="blocking")
        self.assertEqual((code, out), (2, ""))
        blocking, report = err.split("Report-only", 1)
        self.assertIn("handler.py:3 [S110]", blocking)
        self.assertNotIn("DTZ005", blocking)
        self.assertIn("handler.py:7 [DTZ005]", report)
        self.assertIn("1 blocking", err)

    def test_blocking_mode_lets_a_report_only_violation_through_and_shows_it(self):
        new = [{"rule": "BLE001", "line": 5, "message": "Do not catch blind exception: `Exception`"}]
        code, out, err = self.run_with([], new, mode="blocking")
        self.assertEqual((code, err), (0, ""))
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("handler.py:5 [BLE001]", context)
        self.assertIn("Report-only", context)

    def test_a_ruff_that_cannot_answer_is_silent(self):
        with mock.patch.object(gate, "ruff_findings", return_value=None):
            self.assertEqual(self.run_gate(self.payload()), (0, "", ""))


class MissingTools(Case):
    def hook(self, payload, path_dir):
        return subprocess.run([sys.executable, GATE_PATH], input=json.dumps(payload), capture_output=True,
                              text=True, timeout=30, env=_paths.hook_env(PATH=path_dir))

    def test_without_ruff_the_gate_skips_silently(self):
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty)
        path = write(self.tmp, "pkg/a.py", "try:\n    x = 1\nexcept:\n    pass\n")
        started = time.monotonic()
        proc = self.hook(write_payload(path, "try:\n    x = 1\nexcept:\n    pass\n"), empty)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        self.assertLess(time.monotonic() - started, 3.0)

    def test_bad_stdin_is_ignored(self):
        proc = subprocess.run([sys.executable, GATE_PATH], input="not json", capture_output=True, text=True,
                              timeout=30, env=_paths.hook_env())
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))


@unittest.skipUnless(RUFF, "ruff is not on PATH")
class RealRuff(Case):
    """The gate as the hook runs it, against the ruff on this machine."""

    timings = []

    @classmethod
    def tearDownClass(cls):
        if cls.timings:
            sys.stderr.write("\nasf-python gate: %d runs, max %.3f s, mean %.3f s\n"
                             % (len(cls.timings), max(cls.timings), sum(cls.timings) / len(cls.timings)))

    def hook(self, payload):
        started = time.monotonic()
        proc = subprocess.run([sys.executable, GATE_PATH], input=json.dumps(payload), capture_output=True,
                              text=True, timeout=30, env=_paths.hook_env())
        seconds = time.monotonic() - started
        type(self).timings.append(seconds)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"] if proc.stdout else ""
        return context, seconds

    def test_a_new_bare_except_pass_is_reported_with_its_rules_and_line_under_three_seconds(self):
        before = "def load(path):\n    try:\n        return open(path).read()\n    except OSError:\n        return ''\n"
        after = "def load(path):\n    try:\n        return open(path).read()\n    except:\n        pass\n"
        path = write(self.tmp, "pkg/load.py", after)
        context, seconds = self.hook(edit_payload(path, "except OSError:\n        return ''",
                                                  "except:\n        pass", before))
        self.assertIn("load.py:4 [E722]", context)
        self.assertIn("load.py:4 [S110]", context)
        self.assertLess(seconds, 3.0)

    def test_a_pre_existing_violation_is_not_reported(self):
        before = "import os\n\nVALUE = 1\n"
        after = "import os\n\nVALUE = 2\n"
        path = write(self.tmp, "pkg/a.py", after)
        context, _ = self.hook(edit_payload(path, "VALUE = 1", "VALUE = 2", before))
        self.assertEqual(context, "")

    def test_report_only_rules_and_the_timeout_check_are_listed_apart(self):
        after = ("import datetime\nimport requests\n\n\ndef stamp():\n    return datetime.datetime.now()\n\n\n"
                 "def fetch(url):\n    return requests.get(url)\n")
        path = write(self.tmp, "pkg/fetch.py", after)
        context, seconds = self.hook(write_payload(path, after))
        blocking, report = context.split("Report-only", 1)
        self.assertIn("fetch.py:10 [ASF100]", blocking)
        self.assertIn("fetch.py:6 [DTZ005]", report)
        self.assertLess(seconds, 3.0)

    def test_the_project_config_replaces_the_built_in_selection(self):
        write(self.tmp, "pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff.lint]\nselect = ['E741']\n")
        after = "import datetime\n\nl = datetime.datetime.now()\n"
        path = write(self.tmp, "pkg/cfg.py", after)
        context, _ = self.hook(write_payload(path, after))
        self.assertIn("cfg.py:3 [E741]", context)
        self.assertNotIn("DTZ005", context)


if __name__ == "__main__":
    unittest.main()
