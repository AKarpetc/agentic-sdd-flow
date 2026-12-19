"""Unit tests for shared/active_pack.py: the mark that names a run's language packs."""

import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths

active_pack = _paths.load_module("active_pack", os.path.join(_paths.REPO_ROOT, "shared", "active_pack.py"))

T0 = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True, timeout=30)


class ActivePackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        env = mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": os.path.dirname(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def mark_file(self, directory):
        return os.path.join(directory, ".superpowers", "sdd", "active-pack.json")

    def put_raw(self, text):
        path = self.mark_file(self.root)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_read_absent_is_none(self):
        self.assertIsNone(active_pack.read(self.root, now=T0))

    def test_write_then_read_round_trip(self):
        first = active_pack.write(self.root, "run-1", ["asf-python"], ["a.py"], now=T0)
        later = T0 + timedelta(hours=1)
        second = active_pack.write(self.root, "run-1", ["asf-python", "asf-typescript"], ["a.py", "b.ts"], now=later)

        self.assertEqual(first["startedAt"], "2026-12-19T10:00:00Z")
        self.assertEqual(second, {
            "runId": "run-1",
            "packs": ["asf-python", "asf-typescript"],
            "files": ["a.py", "b.ts"],
            "startedAt": "2026-12-19T10:00:00Z",
            "updatedAt": "2026-12-19T11:00:00Z",
        })
        self.assertEqual(active_pack.read(self.root, now=later), second)
        with open(self.mark_file(self.root), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), second)
        self.assertEqual(os.listdir(os.path.dirname(self.mark_file(self.root))), ["active-pack.json"])

    def test_write_of_another_run_starts_afresh(self):
        active_pack.write(self.root, "run-1", ["asf-python"], [], now=T0)
        mark = active_pack.write(self.root, "run-2", ["asf-python"], [], now=T0 + timedelta(minutes=5))
        self.assertEqual(mark["startedAt"], "2026-12-19T10:05:00Z")

    def test_stale_mark_is_none(self):
        active_pack.write(self.root, "run-1", ["asf-dotnet"], [], now=T0)
        self.assertIsNotNone(active_pack.read(self.root, now=T0 + timedelta(hours=6)))
        self.assertIsNone(active_pack.read(self.root, now=T0 + timedelta(hours=7)))

    def test_mark_dated_more_than_an_hour_ahead_is_none(self):
        active_pack.write(self.root, "run-1", ["asf-dotnet"], [], now=T0)
        self.assertIsNotNone(active_pack.read(self.root, now=T0 - timedelta(hours=1)))
        self.assertIsNone(active_pack.read(self.root, now=T0 - timedelta(hours=1, minutes=1)))

    def test_malformed_mark_is_none(self):
        good = {"runId": "r", "packs": ["asf-dotnet"], "files": [],
                "startedAt": "2026-12-19T10:00:00Z", "updatedAt": "2026-12-19T10:00:00Z"}
        cases = [
            '{"runId": "r", "packs": ["asf-dot',
            "[]",
            "",
            json.dumps(dict(good, packs="asf-dotnet")),
            json.dumps(dict(good, packs=["asf-dotnet", 3])),
            json.dumps(dict(good, updatedAt="yesterday")),
            json.dumps({k: v for k, v in good.items() if k != "runId"}),
        ]
        for text in cases:
            with self.subTest(text=text):
                self.put_raw(text)
                self.assertIsNone(active_pack.read(self.root, now=T0))
        self.put_raw(json.dumps(good))
        self.assertEqual(active_pack.read(self.root, now=T0), good)

    def test_mark_found_from_a_worktree(self):
        main = os.path.join(self.root, "main")
        os.makedirs(main)
        git("init", "-q", cwd=main)
        git("commit", "-q", "--allow-empty", "-m", "init", cwd=main)
        worktree = os.path.join(self.root, "wave")
        git("worktree", "add", "-q", "--detach", worktree, cwd=main)

        self.assertEqual(active_pack.main_checkout(worktree), main)
        active_pack.write(worktree, "run-1", ["asf-swift"], ["App/A.swift"], now=T0)

        self.assertTrue(os.path.isfile(self.mark_file(main)))
        self.assertFalse(os.path.exists(self.mark_file(worktree)))
        self.assertEqual(active_pack.read(main, now=T0)["packs"], ["asf-swift"])
        self.assertEqual(active_pack.read(worktree, now=T0)["runId"], "run-1")

    def test_main_checkout_outside_git_is_the_project_dir(self):
        self.assertEqual(active_pack.main_checkout(self.root), self.root)
        with mock.patch.object(active_pack.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertEqual(active_pack.main_checkout(self.root), self.root)

    def test_clear_only_own_run(self):
        active_pack.write(self.root, "run-1", ["asf-python"], [], now=T0)
        self.assertFalse(active_pack.clear(self.root, "run-2"))
        self.assertTrue(os.path.isfile(self.mark_file(self.root)))
        self.assertTrue(active_pack.clear(self.root, "run-1"))
        self.assertFalse(os.path.exists(self.mark_file(self.root)))
        self.assertFalse(active_pack.clear(self.root))

        active_pack.write(self.root, "run-3", ["asf-python"], [], now=T0)
        self.assertTrue(active_pack.clear(self.root))
        self.assertFalse(os.path.exists(self.mark_file(self.root)))

    def test_names_pack_none_without_mark(self):
        self.assertIsNone(active_pack.names_pack(None, "asf-dotnet"))
        mark = active_pack.write(self.root, "run-1", ["asf-python", "asf-typescript"], [], now=T0)
        self.assertTrue(active_pack.names_pack(mark, "asf-typescript"))
        self.assertFalse(active_pack.names_pack(mark, "asf-dotnet"))

    def test_names_pack_none_for_a_mark_naming_no_pack(self):
        mark = active_pack.write(self.root, "run-1", [], [], now=T0)
        self.assertIsNone(active_pack.names_pack(mark, "asf-dotnet"))


if __name__ == "__main__":
    unittest.main()
