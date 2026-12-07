"""Unit tests for scripts/check-private-terms.py."""

import os
import subprocess
import sys
import tempfile
import unittest

import _paths

SCRIPT = os.path.join(_paths.REPO_SCRIPTS, "check-private-terms.py")


class CheckPrivateTermsTests(unittest.TestCase):
    def setUp(self):
        self.mod = _paths.load_module("check_private_terms", SCRIPT)

    def _run(self, args, cwd, env=None):
        run_env = _paths.hook_env()
        if env:
            run_env.update(env)
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=cwd,
            env=run_env,
            capture_output=True,
            text=True,
        )

    def test_load_patterns_ignores_comments_and_blanks(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = os.path.join(tmp, "denylist.txt")
            with open(dl, "w", encoding="utf-8") as handle:
                handle.write("# comment\n\nSecretCorp\nre:PROJ-[0-9]+\n  \n")
            patterns = self.mod.load_patterns(dl)
            self.assertEqual([label for label, _ in patterns], ["SecretCorp", "re:PROJ-[0-9]+"])

    def test_scan_detects_case_insensitive_substring_and_regex(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = os.path.join(tmp, "denylist.txt")
            with open(dl, "w", encoding="utf-8") as handle:
                handle.write("SecretCorp\nre:INTERNAL-[0-9]+\n")
            target = os.path.join(tmp, "readme.md")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("clean line\nmentions secretcorp here\nand INTERNAL-42\n")

            res = self._run(["--denylist", dl, target], cwd=tmp)
            self.assertEqual(res.returncode, 1)
            self.assertIn("readme.md:2:", res.stdout)
            self.assertIn("SecretCorp", res.stdout)
            self.assertIn("readme.md:3:", res.stdout)
            self.assertIn("INTERNAL-[0-9]+", res.stdout)

    def test_scan_passes_clean_files_and_skips_binaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = os.path.join(tmp, "denylist.txt")
            with open(dl, "w", encoding="utf-8") as handle:
                handle.write("SecretCorp\n")
            text_file = os.path.join(tmp, "clean.md")
            with open(text_file, "w", encoding="utf-8") as handle:
                handle.write("public documentation only\n")
            bin_file = os.path.join(tmp, "img.bin")
            with open(bin_file, "wb") as handle:
                handle.write(b"\x00\x01SecretCorp\x00\xff")

            res = self._run(["--denylist", dl, text_file, bin_file], cwd=tmp)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_missing_denylist_fails_closed_by_default_and_allows_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "nope.txt")
            target = os.path.join(tmp, "a.txt")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("hello\n")

            closed = self._run(["--denylist", missing, target], cwd=tmp)
            self.assertEqual(closed.returncode, 2)

            allowed = self._run(["--denylist", missing, "--allow-missing", target], cwd=tmp)
            self.assertEqual(allowed.returncode, 0)

    def test_env_var_supplies_denylist_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = os.path.join(tmp, "deny.txt")
            with open(dl, "w", encoding="utf-8") as handle:
                handle.write("PrivateBrand\n")
            target = os.path.join(tmp, "doc.md")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("PrivateBrand leaked\n")

            res = self._run([target], cwd=tmp, env={"ASF_DENYLIST": dl})
            self.assertEqual(res.returncode, 1)
            self.assertIn("PrivateBrand", res.stdout)


if __name__ == "__main__":
    unittest.main()
