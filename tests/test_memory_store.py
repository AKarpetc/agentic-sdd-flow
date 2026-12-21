"""Memory store: scopes, the candidate queue, owner records and the secret filter."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import memory, redact

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)


def git(cwd: Path, *argv: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *argv], check=True, capture_output=True, text=True,
                          timeout=10).stdout.strip()


class SecretFilterTest(unittest.TestCase):
    def test_contains_secret_catches_tokens_and_spares_paths(self):
        for text in ("use glpat-AbCdEf0123456789xyz", "https://bob:hunter2@git.example.com",
                     "password = s3cret", "export OPENAI=sk-abcdefghijklmnopqrstuvwx",
                     "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345"):
            with self.subTest(text=text):
                self.assertTrue(redact.contains_secret(text))
        for text in ("src/Acme.Search.Infrastructure/Caching/CategoryProductsCache.cs",
                     "Server builds with .NET 11 SDK from ~/.dotnet-11",
                     "the token cache expires after 30 min"):
            with self.subTest(text=text):
                self.assertFalse(redact.contains_secret(text))


class StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.mem = memory.Memory(self.dir / "memory.db", clock=lambda: T0)
        self.addCleanup(self.mem.close)
        self.scope = memory.Scope("acme-api", "abc123")


class CandidateTest(StoreCase):
    def test_a_secret_candidate_is_rejected_and_stored_nowhere(self):
        out = self.mem.propose("token: abc123def", "semantic", "found it", self.scope)
        self.assertEqual(out["state"], "rejected")
        self.assertEqual(out["message"], "secret-like text, not stored")
        self.assertEqual(self.mem.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)
        ops = self.mem.ops()
        self.assertEqual([o["op"] for o in ops], ["REJECT"])
        self.assertNotIn("abc123def", repr(ops))

    def test_a_fact_over_500_characters_is_rejected(self):
        out = self.mem.propose("x" * 501, "semantic", "long", self.scope)
        self.assertEqual((out["state"], out["message"]),
                         ("rejected", "one fact per record: at most 500 characters"))

    def test_the_same_pending_text_is_not_queued_twice(self):
        first = self.mem.propose("Stand answers Login failed.", "semantic", "seen", self.scope)
        second = self.mem.propose("stand answers  login failed", "episodic", "again", self.scope)
        self.assertEqual(first["state"], "queued")
        self.assertEqual(first["message"], f"queued #{first['id']}; the consolidator decides after the session")
        self.assertEqual((second["state"], second["id"], second["message"]),
                         ("duplicate", first["id"], f"already queued #{first['id']}"))
        other = self.mem.propose("Stand answers Login failed.", "semantic", "seen", memory.Scope("banners", "x"))
        self.assertEqual(other["state"], "queued")

    def test_owner_records_go_straight_in_with_full_confidence(self):
        rec = self.mem.add_owner("Server builds with .NET 11 SDK", self.scope)
        self.assertEqual((rec["source"], rec["confidence"], rec["status"], rec["repo"]),
                         ("owner", 1.0, "active", "acme-api"))
        self.assertEqual([r["id"] for r in self.mem.records(self.scope)], [rec["id"]])
        self.assertEqual([o["op"] for o in self.mem.ops()], ["ADD"])
        self.assertEqual(self.mem.pending(), [])

    def test_unknown_kind_is_an_error(self):
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.propose("fact", "rumour", "x", self.scope)


class ScopeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "checkout"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-q", "--allow-empty",
            "-m", "root")
        git(self.repo, "remote", "add", "origin", "https://git.example.com/acme/acme-api.git")
        self.root = git(self.repo, "rev-list", "--max-parents=0", "HEAD")
        env = patch.dict(os.environ, {"ASF_MEMORY_DIR": str(self.tmp / "mem")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ASF_MEMORY_REPO", None)

    def test_scope_prefers_the_argument_then_env_then_git(self):
        self.assertEqual(memory.scope_for(str(self.repo)), memory.Scope("acme-api", self.root))
        with patch.dict(os.environ, {"ASF_MEMORY_REPO": "other"}):
            self.assertEqual(memory.scope_for(str(self.repo)).repo, "other")
        self.assertEqual(memory.scope_for(str(self.repo), repo="banners").repo, "banners")
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(memory.scope_for(str(outside)), memory.Scope("", ""))
        self.assertEqual(memory.scope_for(None), memory.Scope("", ""))

    def test_scope_works_in_a_worktree(self):
        tree = self.tmp / "tree"
        git(self.repo, "worktree", "add", "-q", "-b", "f/x", str(tree))
        self.assertEqual(memory.scope_for(str(tree)), memory.Scope("acme-api", self.root))

    def test_without_origin_the_folder_name_is_the_repo(self):
        git(self.repo, "remote", "remove", "origin")
        self.assertEqual(memory.scope_for(str(self.repo)), memory.Scope("checkout", self.root))

    def test_an_explicit_repo_takes_the_id_from_earlier_entries(self):
        mem = memory.Memory()
        self.addCleanup(mem.close)
        mem.add_owner("fact", memory.Scope("acme-api", self.root))
        self.assertEqual(memory.scope_for(None, repo="acme-api"), memory.Scope("acme-api", self.root))

    def test_memory_dir_follows_ASF_MEMORY_DIR(self):
        self.assertEqual(memory.memory_dir(), self.tmp / "mem")


if __name__ == "__main__":
    unittest.main()
