"""Memory recall: words and word parts within a repository, the session block, forget and undo."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import memory

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
SHOP = memory.Scope("acme-api", "root-shop")
BANNERS = memory.Scope("banners", "root-banners")
USER = memory.Scope("", "")


class Clock:
    def __init__(self) -> None:
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


class RecallCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = Clock()
        self.mem = memory.Memory(self.dir / "memory.db", clock=self.clock)
        self.addCleanup(self.mem.close)

    def add(self, text: str, scope: memory.Scope = SHOP, source: str = "agent:w1", confidence: float = 0.7,
            kind: str = "semantic") -> int:
        with self.mem.tx():
            rid = self.mem.insert_record(text, kind, scope, source, confidence, verified_by="w2")
        return rid


class RecallTest(RecallCase):
    def test_another_word_form_finds_the_record_through_trigram(self):
        if not self.mem.has_trigram:
            self.skipTest("SQLite without the trigram tokenizer")
        rid = self.add("Стенд отвечает Login failed, когда его база снесена")
        self.assertEqual([r["id"] for r in self.mem.recall("стенды логин", SHOP)], [rid])

    def test_recall_stays_in_its_repository_and_sees_user_records(self):
        shop = self.add("cache refresh runs every 5 minutes")
        self.add("cache refresh is manual", BANNERS)
        user = self.add("cache dashboards live in Grafana", USER)
        self.assertEqual(sorted(r["id"] for r in self.mem.recall("cache", SHOP)), sorted([shop, user]))

    def test_superseded_archived_and_expired_records_are_never_returned(self):
        live = self.add("build with make all")
        for status in ("superseded", "archived"):
            rid = self.add(f"build with make {status}")
            self.mem.db.execute("UPDATE records SET status = ? WHERE id = ?", (status, rid))
        expired = self.add("build with make old")
        self.mem.db.execute("UPDATE records SET expires_at = ? WHERE id = ?",
                            ((T0 - timedelta(days=1)).isoformat(), expired))
        self.assertEqual([r["id"] for r in self.mem.recall("build make", SHOP)], [live])

    def test_fresh_confident_records_rank_first(self):
        old = self.add("deploy needs the werf token from Vault", confidence=0.5)
        self.clock.at = T0 + timedelta(days=400)
        fresh = self.add("deploy needs the werf token from Vault and a VPN")
        self.assertEqual([r["id"] for r in self.mem.recall("deploy werf", SHOP)], [fresh, old])

    def test_recall_counts_a_use_at_most_once_an_hour(self):
        rid = self.add("tests need Docker")
        self.mem.recall("docker", SHOP)
        self.mem.recall("docker", SHOP)
        self.assertEqual(self.mem.get(rid)["access_count"], 1)
        self.clock.at = T0 + timedelta(hours=2)
        self.mem.recall("docker", SHOP)
        self.assertEqual(self.mem.get(rid)["access_count"], 2)

    def test_a_query_of_punctuation_only_returns_nothing(self):
        self.add("anything")
        self.assertEqual(self.mem.recall('"*:', SHOP), [])


class ContextTest(RecallCase):
    def test_context_puts_owner_records_first_and_caps_at_8_and_6000_chars(self):
        for i in range(10):
            self.add(f"agent fact {i}", confidence=0.5 + i / 100)
        owner = self.add("owner repo fact", source="owner", confidence=1.0)
        user_owner = self.add("owner user fact", USER, source="owner", confidence=1.0)
        block = self.mem.context(SHOP)
        lines = block.splitlines()
        self.assertEqual(lines[0], '<memory source="asf-hub" repo="acme-api">')
        self.assertEqual(lines[1], memory.CONTEXT_LEAD)
        facts = [line for line in lines if line.startswith("[m:")]
        self.assertEqual(len(facts), 8)
        self.assertTrue(facts[0].startswith(f"[m:{owner}] owner repo fact (owner, 2026-12-21)"))
        self.assertTrue(facts[1].startswith(f"[m:{user_owner}] "))
        self.assertTrue(facts[2].startswith("[m:") and "agent fact 9" in facts[2])
        self.assertEqual(lines[-1], "</memory>")

    def test_context_stops_before_6000_characters(self):
        for i in range(8):
            self.add(f"{i} " + "x" * 898)
        self.assertLessEqual(len(self.mem.context(SHOP)), 6000)

    def test_context_is_empty_without_records(self):
        self.assertEqual(self.mem.context(SHOP), "")

    def test_open_existing_creates_no_file(self):
        missing = self.dir / "other" / "memory.db"
        self.assertIsNone(memory.Memory.open_existing(missing))
        self.assertFalse(missing.exists())
        found = memory.Memory.open_existing(self.dir / "memory.db")
        self.assertIsNotNone(found)
        found.close()


class ForgetUndoTest(RecallCase):
    def test_forget_and_undo_keep_owner_records_for_the_owner(self):
        rid = self.mem.add_owner("owner fact", SHOP)["id"]
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.forget(rid, "wrong", "w1")
        self.mem.forget(rid, "wrong", "owner", owner=True)
        self.assertEqual(self.mem.get(rid)["status"], "archived")
        forget_op = self.mem.ops()[0]
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.undo(forget_op["id"], "w1")
        self.mem.undo(forget_op["id"], "owner", owner=True)
        self.assertEqual(self.mem.get(rid)["status"], "active")
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.undo(forget_op["id"], "owner", owner=True)

    def test_undo_of_an_update_restores_both_records(self):
        old = self.add("Server needs .NET 10")
        with self.mem.tx():
            before = {str(old): self.mem.get(old)}
            new = self.mem.insert_record("Server needs .NET 11", "semantic", SHOP, "agent:w1", 0.7, verified_by="w2")
            self.mem.db.execute("UPDATE records SET status = 'superseded', superseded_by = ? WHERE id = ?",
                                (new, old))
            before[str(new)] = None
            op = self.mem.journal("UPDATE", "consolidator", "newer SDK", record_id=new, target_id=old,
                                  before=before)
        self.mem.undo(op, "owner", owner=True)
        self.assertEqual((self.mem.get(old)["status"], self.mem.get(old)["superseded_by"]), ("active", None))
        self.assertEqual(self.mem.get(new)["status"], "archived")
        self.assertEqual([r["id"] for r in self.mem.recall("Server", SHOP)], [old])

    def test_undo_of_an_owner_add_needs_the_owner(self):
        self.mem.add_owner("owner fact", SHOP)
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.undo(self.mem.ops()[0]["id"], "w1")


if __name__ == "__main__":
    unittest.main()
