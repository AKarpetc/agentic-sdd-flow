"""Unit tests for scripts/export-skills.py and distribution.json."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

import _paths

SCRIPT = os.path.join(_paths.REPO_SCRIPTS, "export-skills.py")


class ExportSkillsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)

    def _write(self, rel, content):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def _run(self, args):
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            env=_paths.hook_env(),
            capture_output=True,
            text=True,
        )

    def _valid_skill(self, name="my-skill", body="Do the thing cleanly.\n"):
        self._write(
            f"skills/{name}/SKILL.md",
            f"---\nname: {name}\ndescription: Helpful standalone skill.\nlicense: MIT\nmetadata:\n  version: \"0.1.0\"\n---\n\n# {name}\n\n{body}",
        )
        self._write(f"skills/{name}/references/guide.md", "# Guide\n")

    def test_exports_valid_skill_to_zip(self):
        self._valid_skill("clean-skill")
        dist = self._write("distribution.json", json.dumps({
            "skills": [{"name": "clean-skill", "version": "0.1.0", "price": "free"}]
        }))
        out_dir = os.path.join(self.tmp, "dist", "skills")

        res = self._run(["--root", self.tmp, "--distribution", dist, "--out-dir", out_dir, "--allow-missing-denylist"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        archive = os.path.join(out_dir, "clean-skill.zip")
        self.assertTrue(os.path.isfile(archive))
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
        self.assertIn("clean-skill/SKILL.md", names)
        self.assertIn("clean-skill/references/guide.md", names)

    def test_rejects_plugin_coupled_references(self):
        self._valid_skill("coupled-skill", body="Run ${CLAUDE_PLUGIN_ROOT}/bin/foo and agentic-sdd-flow:bar.\n")
        dist = self._write("distribution.json", json.dumps({
            "skills": [{"name": "coupled-skill", "version": "0.1.0", "price": "free"}]
        }))

        res = self._run(["--root", self.tmp, "--distribution", dist, "--check", "--allow-missing-denylist"])
        self.assertEqual(res.returncode, 1)
        self.assertIn("CLAUDE_PLUGIN_ROOT", res.stderr)
        self.assertIn("agentic-sdd-flow:", res.stderr)

    def test_rejects_third_party_skill_listed_in_notices(self):
        self._valid_skill("borrowed-skill")
        self._write("THIRD_PARTY_NOTICES.md", "- `skills/borrowed-skill` is copied from upstream (MIT).\n")
        dist = self._write("distribution.json", json.dumps({
            "skills": [{"name": "borrowed-skill", "version": "0.1.0", "price": "free"}]
        }))

        res = self._run(["--root", self.tmp, "--distribution", dist, "--check", "--allow-missing-denylist"])
        self.assertEqual(res.returncode, 1)
        self.assertIn("third-party", res.stderr.lower())

    def test_rejects_invalid_frontmatter_and_denylist_hit(self):
        self._write(
            "skills/Bad_Name/SKILL.md",
            "---\nname: Bad_Name\ndescription: Short.\n---\n\nMentions SecretCorp.\n",
        )
        dl = self._write("denylist.txt", "SecretCorp\n")
        dist = self._write("distribution.json", json.dumps({
            "skills": [{"name": "Bad_Name", "version": "0.1.0", "price": "free"}]
        }))

        res = self._run(["--root", self.tmp, "--distribution", dist, "--check", "--denylist", dl])
        self.assertEqual(res.returncode, 1)
        self.assertIn("name", res.stderr.lower())
        self.assertIn("license", res.stderr.lower())
        self.assertIn("SecretCorp", res.stderr)

    def test_repo_distribution_passes_check(self):
        res = self._run(["--check", "--allow-missing-denylist"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
