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

    def _repo(self, tmp):
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "init", "-q", repo], check=True)
        denylist = os.path.join(tmp, "deny.txt")
        with open(denylist, "w", encoding="utf-8") as handle:
            handle.write("secretco\n")
        return repo, git, denylist

    def _commit(self, repo, git, text, message="change", email=None):
        with open(os.path.join(repo, "a.txt"), "w", encoding="utf-8") as handle:
            handle.write(text)
        subprocess.run(git + ["add", "a.txt"], check=True)
        cmd = list(git)
        if email:
            cmd[cmd.index("user.email=t@example.com")] = "user.email=" + email
        subprocess.run(cmd + ["commit", "-q", "-m", message], check=True)
        return subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()

    def test_range_scans_lines_a_later_commit_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, git, denylist = self._repo(tmp)
            first = self._commit(repo, git, "clean\n")
            leaked = self._commit(repo, git, "clean\nSecretCo internal host\n")
            self._commit(repo, git, "clean\n")
            res = self._run(["--denylist", denylist, "--range", first + "..HEAD"], cwd=repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn(leaked[:7], res.stdout)
            self.assertIn("a.txt", res.stdout)
            self.assertEqual(self._run(["--denylist", denylist], cwd=repo).returncode, 0)

    def test_range_scans_commit_messages_and_authors(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, git, denylist = self._repo(tmp)
            first = self._commit(repo, git, "one\n")
            self._commit(repo, git, "two\n", email="me@secretco.com")
            res = self._run(["--denylist", denylist, "--range", first + "..HEAD"], cwd=repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("author", res.stdout)

    def test_pre_push_scans_the_commits_being_pushed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, git, denylist = self._repo(tmp)
            self._commit(repo, git, "one\n")
            head = self._commit(repo, git, "two\n", message="Mention SecretCo")
            zero = "0" * 40
            stdin = "refs/heads/x %s refs/heads/x %s\n" % (head, zero)
            res = subprocess.run([sys.executable, SCRIPT, "--denylist", denylist, "--pre-push"], cwd=repo,
                                 env=_paths.hook_env(), input=stdin, capture_output=True, text=True)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("message", res.stdout)
            clean = subprocess.run([sys.executable, SCRIPT, "--denylist", denylist, "--pre-push"], cwd=repo,
                                   env=_paths.hook_env(), input="refs/heads/x %s refs/heads/x %s\n" % (zero, zero),
                                   capture_output=True, text=True)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)

    def test_force_push_over_a_remote_tip_this_clone_does_not_have_still_scans(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, git, denylist = self._repo(tmp)
            self._commit(repo, git, "one\n")
            head = self._commit(repo, git, "two SecretCo\n")
            stdin = "refs/heads/x %s refs/heads/x %s\n" % (head, "1" * 40)
            res = subprocess.run([sys.executable, SCRIPT, "--denylist", denylist, "--pre-push"], cwd=repo,
                                 env=_paths.hook_env(), input=stdin, capture_output=True, text=True)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn(head[:7], res.stdout)


if __name__ == "__main__":
    unittest.main()
