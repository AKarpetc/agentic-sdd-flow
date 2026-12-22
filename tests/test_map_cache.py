"""Repository map cache: the repository part of a context pack, saved by commit and reused while its sources hold."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths

SCRIPT = Path(_paths.CORE_ROOT) / "bin" / "map-cache.py"
PACK = """# Context pack

<!-- repo-map:begin -->
- **Project layout**: one package, src/acme.
- **Build & test commands**: `python3 -m unittest`.
<!-- repo-map:end -->
- **Files the plan touches**: src/acme/orders.py → task 1.
"""


def git(cwd: Path, *argv: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *argv], check=True, capture_output=True, text=True,
                          timeout=10).stdout.strip()


class MapCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "acme"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        for name in ("pyproject.toml", "src/acme/orders.py", "tests/test_orders.py"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("x\n", encoding="utf-8")
        self.commit("init")
        self.pack = self.tmp / "context-pack.md"
        self.pack.write_text(PACK, encoding="utf-8")

    def commit(self, message: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def run_cache(self, *argv: str, version: str | None = None) -> dict:
        env = dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps"))
        if version:
            env["ASF_MAP_FORMAT"] = version
        out = subprocess.run([sys.executable, str(SCRIPT), *argv, "--project-dir", str(self.repo)],
                             capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def save(self, version: str | None = None) -> dict:
        return self.run_cache("save", "--pack", str(self.pack), "--sources", "pyproject.toml", "src/acme/orders.py",
                              version=version)

    def test_without_a_saved_map_find_says_none(self):
        self.assertEqual(self.run_cache("find")["status"], "none")

    def test_a_saved_map_is_fresh_when_only_other_files_changed(self):
        self.save()
        (self.repo / "tests" / "test_orders.py").write_text("y\n", encoding="utf-8")
        self.commit("tests only")
        found = self.run_cache("find")
        self.assertEqual(found["status"], "fresh")
        self.assertIn("Project layout", Path(found["path"]).read_text(encoding="utf-8"))
        self.assertNotIn("Files the plan touches", Path(found["path"]).read_text(encoding="utf-8"))

    def test_a_changed_source_makes_it_stale_with_the_files(self):
        self.save()
        (self.repo / "pyproject.toml").write_text("y\n", encoding="utf-8")
        self.commit("build file")
        found = self.run_cache("find")
        self.assertEqual((found["status"], found["changed"]), ("stale", ["pyproject.toml"]))

    def test_an_uncommitted_change_to_a_source_counts(self):
        self.save()
        (self.repo / "src" / "acme" / "orders.py").write_text("y\n", encoding="utf-8")
        self.assertEqual(self.run_cache("find")["status"], "stale")

    def test_a_map_from_a_commit_that_is_not_an_ancestor_is_not_used(self):
        self.save()
        git(self.repo, "checkout", "-q", "--orphan", "other")
        self.commit("unrelated history")
        self.assertEqual(self.run_cache("find")["status"], "none")

    def test_another_format_version_is_not_reused(self):
        self.save(version="0.11.2")
        self.assertEqual(self.run_cache("find", version="1.0.0")["status"], "none")

    def test_the_newest_ancestor_map_wins(self):
        self.save()
        (self.repo / "pyproject.toml").write_text("y\n", encoding="utf-8")
        head = self.commit("build file")
        self.save()
        found = self.run_cache("find")
        self.assertEqual((found["status"], found["sha"]), ("fresh", head))

    def test_a_pack_without_markers_is_refused(self):
        self.pack.write_text("# no markers\n", encoding="utf-8")
        env = dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps"))
        out = subprocess.run([sys.executable, str(SCRIPT), "save", "--pack", str(self.pack), "--sources", "x",
                              "--project-dir", str(self.repo)], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 1)
        self.assertIn("repo-map", out.stderr)


if __name__ == "__main__":
    unittest.main()
