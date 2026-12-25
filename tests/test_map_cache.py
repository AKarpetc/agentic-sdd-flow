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

    def test_a_renamed_source_makes_it_stale(self):
        self.save()
        git(self.repo, "mv", "src/acme/orders.py", "src/acme/sales.py")
        self.commit("rename")
        self.assertEqual(self.run_cache("find")["changed"], ["src/acme/orders.py"])

    def test_an_added_or_removed_manifest_or_rule_file_makes_it_stale(self):
        self.save()
        for name in ("web/package.json", ".claude/rules/api.md"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("{}\n", encoding="utf-8")
        found = self.run_cache("find")
        self.assertEqual((found["status"], found["changed"]), ("stale", [".claude/rules/api.md", "web/package.json"]))
        self.commit("web")
        self.assertEqual(self.run_cache("find")["changed"], [".claude/rules/api.md", "web/package.json"])
        self.save()
        self.assertEqual(self.run_cache("find")["status"], "fresh")
        (self.repo / "web" / "package.json").unlink()
        self.commit("no web")
        self.assertEqual(self.run_cache("find")["changed"], ["web/package.json"])

    def test_the_files_a_pack_is_detected_by_count_in_any_case(self):
        cache = _paths.load_module("map_cache", str(SCRIPT))
        packs = [json.loads(p.read_text(encoding="utf-8")) for p in Path(_paths.REPO_ROOT, "plugins").glob("*/pack.json")]
        names = [name.replace("*", "acme") for pack in packs for name in pack["detect"]
                 if not name.startswith("*.xc")]  # folders, not tracked files
        for name in [*names, "NuGet.Config", "nuget.config", "makefile"]:
            with self.subTest(name=name):
                self.assertTrue(cache.shapes_map(f"src/{name}"))
        self.assertFalse(cache.shapes_map("src/orders.py"))

    def test_a_source_with_a_non_ascii_name_is_compared(self):
        name = "src/acme/заказы.py"
        (self.repo / name).write_text("x\n", encoding="utf-8")
        self.commit("add")
        self.run_cache("save", "--pack", str(self.pack), "--sources", name)
        (self.repo / name).write_text("y\n", encoding="utf-8")
        self.commit("change")
        self.assertEqual(self.run_cache("find")["changed"], [name])

    def test_a_dirty_tree_is_not_saved_but_the_runs_own_folder_does_not_count(self):
        (self.repo / ".superpowers" / "sdd").mkdir(parents=True)
        (self.repo / ".superpowers" / "sdd" / "journal.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.save()["status"], "saved")
        (self.repo / "pyproject.toml").write_text("y\n", encoding="utf-8")
        self.commit("build file")
        (self.repo / "src" / "acme" / "orders.py").write_text("y\n", encoding="utf-8")
        self.assertEqual(self.save()["status"], "dirty")
        self.assertEqual(self.run_cache("find")["changed"], ["pyproject.toml", "src/acme/orders.py"])

    def test_the_closest_ancestor_wins_whatever_the_commit_dates_say(self):
        self.save()
        (self.repo / "tests" / "test_orders.py").write_text("y\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit",
                        "-q", "-m", "older date"], check=True, timeout=10,
                       env=dict(os.environ, GIT_COMMITTER_DATE="2001-01-01T00:00:00Z"))
        head = git(self.repo, "rev-parse", "HEAD")
        self.save()
        self.assertEqual(self.run_cache("find")["sha"], head)

    def test_two_projects_of_one_repository_keep_their_own_maps(self):
        self.save()
        out = subprocess.run([sys.executable, str(SCRIPT), "find", "--project-dir", str(self.repo / "src")],
                             capture_output=True, text=True, env=dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps")),
                             timeout=30)
        self.assertEqual(json.loads(out.stdout)["status"], "none")

    def test_a_broken_map_file_is_passed_over(self):
        folder = Path(self.save()["path"]).parent
        for i, body in enumerate(("[]", "{", '{"sha": 5}', '{"sha": "../../x", "format": "f"}', '{"format": null}')):
            (folder / f"bad{i}.json").write_text(body, encoding="utf-8")
        self.assertEqual(self.run_cache("find")["status"], "fresh")

    def test_a_source_that_is_not_a_tracked_file_of_the_repository_is_refused(self):
        (self.repo / ".gitignore").write_text("local.toml\n", encoding="utf-8")
        (self.repo / "local.toml").write_text("x\n", encoding="utf-8")
        self.commit("ignore")
        env = dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps"))
        for bad in ("src", "src/", str(self.repo / "pyproject.toml"), "pyproject.*", "pyproject.tml", "local.toml"):
            with self.subTest(bad=bad):
                out = subprocess.run([sys.executable, str(SCRIPT), "save", "--pack", str(self.pack), "--sources",
                                      "pyproject.toml", bad, "--project-dir", str(self.repo)], capture_output=True,
                                     text=True, env=env, timeout=30)
                self.assertEqual(out.returncode, 1)
                self.assertIn(bad.rstrip("/"), out.stderr)
        self.assertEqual(self.run_cache("find")["status"], "none")

    def test_sources_of_a_project_in_a_subfolder_are_relative_to_the_repository_root(self):
        env = dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps"))
        base = [sys.executable, str(SCRIPT)]
        project = ["--project-dir", str(self.repo / "src")]
        subprocess.run([*base, "save", "--pack", str(self.pack), "--sources", "./pyproject.toml", *project], check=True,
                       capture_output=True, env=env, timeout=30)
        (self.repo / "pyproject.toml").write_text("y\n", encoding="utf-8")
        self.commit("build file")
        out = subprocess.run([*base, "find", *project], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(json.loads(out.stdout)["changed"], ["pyproject.toml"])

    def test_an_added_agent_instructions_file_makes_it_stale(self):
        self.save()
        for name in ("CLAUDE.md", "src/AGENTS.md"):
            (self.repo / name).write_text("rules\n", encoding="utf-8")
        self.commit("instructions")
        self.assertEqual(self.run_cache("find")["changed"], ["CLAUDE.md", "src/AGENTS.md"])

    def test_a_pack_without_markers_is_refused(self):
        self.pack.write_text("# no markers\n", encoding="utf-8")
        env = dict(os.environ, ASF_MAP_DIR=str(self.tmp / "maps"))
        out = subprocess.run([sys.executable, str(SCRIPT), "save", "--pack", str(self.pack), "--sources", "x",
                              "--project-dir", str(self.repo)], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 1)
        self.assertIn("repo-map", out.stderr)


if __name__ == "__main__":
    unittest.main()
