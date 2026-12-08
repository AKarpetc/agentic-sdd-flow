"""The asf-typescript write gate: new ESLint violations only, advisory by default, silent when a tool is missing."""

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

GATE_PATH = os.path.join(_paths.TS_SCRIPTS, "check-lint.py")
gate = _paths.load_module("ts_check_lint", GATE_PATH)
toolchain = gate.ts_toolchain
NODE = shutil.which("node")
READY = bool(NODE) and toolchain.is_ready()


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
        path = write(self.tmp, "src/a.ts", "const a = 2;\n")
        self.assertEqual(gate.before_text(edit_payload(path, "1", "2", "const a = 1;\n"), path, "const a = 2;\n"),
                         "const a = 1;\n")

    def test_a_created_file_has_an_empty_baseline(self):
        path = write(self.tmp, "src/a.ts", "let a: any;\n")
        self.assertEqual(gate.before_text(write_payload(path, "let a: any;\n"), path, "let a: any;\n"), "")

    def test_an_edit_without_the_original_is_reversed(self):
        path = write(self.tmp, "src/a.ts", "let a: any = 1;\n")
        payload = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "a = 1", "new_string": "a: any = 1"}}
        self.assertEqual(gate.before_text(payload, path, "let a: any = 1;\n"), "let a = 1;\n")

    def test_a_multi_edit_is_reversed_in_reverse_order(self):
        after = "let b = 3;\nlet c = 4;\n"
        payload = {"tool_name": "MultiEdit", "tool_input": {"file_path": "x.ts", "edits": [
            {"old_string": "a = 1", "new_string": "b = 2"}, {"old_string": "b = 2", "new_string": "b = 3"},
            {"old_string": "let d", "new_string": "let c"}]}}
        self.assertEqual(gate.before_text(payload, "x.ts", after), "let a = 1;\nlet d = 4;\n")


class Selection(Case):
    def test_only_source_files_inside_a_package_are_linted(self):
        write(self.tmp, "package.json", "{}")
        self.assertIsNotNone(gate.package_root(write(self.tmp, "src/a.ts", "")))
        for rel in ("src/a.py", "node_modules/x/index.js", "dist/a.js", "types/a.d.ts", "coverage/a.js"):
            with self.subTest(rel=rel):
                self.assertFalse(gate.is_source(os.path.join(self.tmp, rel)))
        for rel in ("src/a.ts", "src/A.tsx", "src/a.js", "src/a.jsx", "src/a.mjs", "src/a.cjs"):
            with self.subTest(rel=rel):
                self.assertTrue(gate.is_source(os.path.join(self.tmp, rel)))

    def test_a_file_outside_any_package_is_skipped(self):
        path = write(self.tmp, "loose/a.ts", "let a: any;\n")
        code, out, err = self.run_gate(write_payload(path, "let a: any;\n"))
        self.assertEqual((code, out, err), (0, "", ""))

    def test_the_project_config_wins_only_with_eslint_installed_in_the_project(self):
        write(self.tmp, "package.json", "{}")
        write(self.tmp, "eslint.config.mjs", "export default [];\n")
        self.assertIsNone(gate.project_eslint(self.tmp))
        write(self.tmp, "node_modules/eslint/package.json", "{}")
        self.assertEqual(gate.project_eslint(self.tmp), self.tmp)

    def test_mode_comes_from_the_pack_manifest(self):
        self.assertEqual(gate.gate_settings()["mode"], "advisory")


class Reporting(Case):
    def setUp(self):
        super().setUp()
        write(self.tmp, "package.json", "{}")
        self.path = write(self.tmp, "src/handler.ts", "export const a: any = 1;\nlet b = 2;\n")

    def run_gate(self, payload, env=None):
        with mock.patch.object(gate.ts_toolchain, "is_ready", return_value=True), \
                mock.patch.object(gate.shutil, "which", return_value="/usr/bin/node"):
            return super().run_gate(payload, env)

    def fake_lint(self, before, after):
        return lambda *args, **kwargs: {"before": before, "after": after}

    def test_only_violations_absent_before_the_edit_are_reported(self):
        old = {"rule": "@typescript-eslint/no-explicit-any", "line": 1, "message": "Unexpected any."}
        new = {"rule": "prefer-const", "line": 2, "message": "'b' is never reassigned. Use 'const' instead."}
        moved = dict(old, line=3)
        with mock.patch.object(gate, "lint", self.fake_lint([old], [moved, new])):
            code, out, err = self.run_gate(write_payload(self.path, "x", "y"))
        self.assertEqual(code, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("handler.ts:2 [prefer-const]", context)
        self.assertNotIn("no-explicit-any", context)
        self.assertIn("advisory", context)
        self.assertEqual(err, "")

    def test_nothing_new_means_no_output(self):
        same = [{"rule": "eqeqeq", "line": 4, "message": "Expected '===' and instead saw '=='."}]
        with mock.patch.object(gate, "lint", self.fake_lint(same, same)):
            self.assertEqual(self.run_gate(write_payload(self.path, "x", "y")), (0, "", ""))

    def test_blocking_mode_rejects_the_write(self):
        new = [{"rule": "no-var", "line": 1, "message": "Unexpected var, use let or const instead."}]
        with mock.patch.object(gate, "lint", self.fake_lint([], new)), \
                mock.patch.object(gate, "gate_settings", return_value={"mode": "blocking", "budgetSeconds": 3}):
            code, out, err = self.run_gate(write_payload(self.path, "x", "y"))
        self.assertEqual(code, 2)
        self.assertIn("handler.ts:1 [no-var]", err)
        self.assertEqual(out, "")

    def test_a_lint_that_cannot_run_is_silent(self):
        with mock.patch.object(gate, "lint", return_value=None):
            self.assertEqual(self.run_gate(write_payload(self.path, "x", "y")), (0, "", ""))


class MissingTools(Case):
    def test_without_node_the_gate_skips_silently(self):
        write(self.tmp, "package.json", "{}")
        path = write(self.tmp, "src/a.ts", "let a: any;\n")
        proc = subprocess.run([sys.executable, GATE_PATH], input=json.dumps(write_payload(path, "let a: any;\n")),
                              capture_output=True, text=True, timeout=30,
                              env=_paths.hook_env(PATH=os.path.dirname(sys.executable), ASF_TS_NO_INSTALL="1"))
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_without_the_eslint_cache_the_gate_starts_the_install_and_skips(self):
        write(self.tmp, "package.json", "{}")
        path = write(self.tmp, "src/a.ts", "let a: any;\n")
        started = []
        with mock.patch.object(gate.ts_toolchain, "start_install", side_effect=lambda *a: started.append(1)), \
                mock.patch.object(gate.shutil, "which", return_value="/usr/bin/node"):
            result = self.run_gate(write_payload(path, "let a: any;\n"),
                                   env={"ASF_TS_CACHE_DIR": os.path.join(self.tmp, "no-cache")})
        self.assertEqual(result, (0, "", ""))
        self.assertEqual(started, [1])

    def test_bad_stdin_is_ignored(self):
        proc = subprocess.run([sys.executable, GATE_PATH], input="not json", capture_output=True, text=True,
                              timeout=30, env=_paths.hook_env())
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))


@unittest.skipUnless(READY, "node and the pack's ESLint cache are needed (python3 ts_toolchain.py install)")
class RealEslint(Case):
    """The gate as the hook runs it, against the pack's installed ESLint."""

    def hook(self, payload):
        started = time.monotonic()
        proc = subprocess.run([sys.executable, GATE_PATH], input=json.dumps(payload), capture_output=True,
                              text=True, timeout=30, env=_paths.hook_env(ASF_TS_NO_INSTALL="1"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"] if proc.stdout else ""
        return context, time.monotonic() - started

    def ts_project(self):
        write(self.tmp, "package.json", '{"type": "module"}')
        write(self.tmp, "tsconfig.json", '{"compilerOptions": {"strict": true}}')

    def test_a_new_any_is_reported_with_its_rule_and_line_under_three_seconds(self):
        self.ts_project()
        before = "export function total(items: number[]): number {\n  return items.length;\n}\n"
        after = "export function total(items: any[]): number {\n  return items.length;\n}\n"
        path = write(self.tmp, "src/total.ts", after)
        context, seconds = self.hook(edit_payload(path, "number[]", "any[]", before))
        self.assertIn("total.ts:1 [@typescript-eslint/no-explicit-any]", context)
        self.assertLess(seconds, 3.0)

    def test_a_pre_existing_any_is_not_reported(self):
        self.ts_project()
        before = "export const a: any = 1;\nexport const b = 2;\n"
        after = "export const a: any = 1;\nexport const b = 3;\n"
        path = write(self.tmp, "src/a.ts", after)
        context, _ = self.hook(edit_payload(path, "b = 2", "b = 3", before))
        self.assertEqual(context, "")

    def test_enum_and_dangerous_html_are_restricted_in_tsx(self):
        self.ts_project()
        after = ("export enum Kind { A = 'a' }\n"
                 "export function Note({ html }: { html: string }) {\n"
                 "  return <div dangerouslySetInnerHTML={{ __html: html }} />;\n}\n")
        path = write(self.tmp, "src/Note.tsx", after)
        context, _ = self.hook(write_payload(path, after))
        self.assertIn("Note.tsx:1 [no-restricted-syntax]", context)
        self.assertIn("Note.tsx:3 [no-restricted-syntax]", context)

    def test_a_javascript_only_forge_app_lints_without_types(self):
        write(self.tmp, "package.json", '{"type": "module"}')
        write(self.tmp, "manifest.yml", "modules: {}\n")
        after = ("import { storage } from './infra/storage.js';\n"
                 "export async function handler(event) {\n"
                 "  if (event.id == null) return storage;\n"
                 "  return lookUp(event.id);\n}\n")
        path = write(self.tmp, "src/handlers/resolver.js", after)
        context, seconds = self.hook(write_payload(path, after))
        self.assertIn("resolver.js:4 [no-undef]", context)
        self.assertNotIn("eqeqeq", context, "`== null` is allowed")
        self.assertLess(seconds, 3.0)

    def test_the_project_config_replaces_the_baseline(self):
        write(self.tmp, "package.json", '{"type": "module"}')
        write(self.tmp, "eslint.config.mjs", "export default [{ rules: { 'no-console': 'error' } }];\n")
        os.symlink(os.path.join(toolchain.cache_dir(), "node_modules"), os.path.join(self.tmp, "node_modules"))
        after = "var count = 1;\nconsole.log(count);\n"
        path = write(self.tmp, "src/log.js", after)
        context, _ = self.hook(write_payload(path, after))
        self.assertIn("log.js:2 [no-console]", context)
        self.assertNotIn("no-var", context)


if __name__ == "__main__":
    unittest.main()
