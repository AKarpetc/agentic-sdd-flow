"""Session hub store: sessions, messages with read marks, statuses, locks and the schema version."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import store
from asf_hub.store import Hub, HubBusy, HubError

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, at: datetime = T0):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def tick(self, **kw) -> None:
        self.at += timedelta(**kw)


class FailingCommit:
    """A connection whose first COMMIT fails as if another process held the database."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.failed = False

    def execute(self, sql: str, *args):
        if sql == "COMMIT" and not self.failed:
            self.failed = True
            raise sqlite3.OperationalError("database is locked")
        return self.db.execute(sql, *args)

    def __getattr__(self, name: str):
        return getattr(self.db, name)


class HubTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hub.db"
        self.clock = Clock()
        self.hub = Hub(self.path, clock=self.clock)
        self.addCleanup(self.hub.close)


class PathsTest(unittest.TestCase):
    def test_hub_dir_comes_from_env_else_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"ASF_HUB_DIR": tmp}):
                self.assertEqual(store.hub_dir(), Path(tmp))
                self.assertEqual(store.db_path(), Path(tmp) / "hub.db")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(store.hub_dir(), Path.home() / ".agentic-sdd-flow" / "hub")

    def test_hub_without_path_opens_db_in_hub_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"ASF_HUB_DIR": os.path.join(tmp, "nested")}):
                hub = Hub()
                hub.close()
            self.assertTrue((Path(tmp) / "nested" / "hub.db").is_file())


class SchemaTest(HubTestCase):
    def test_schema_version_is_recorded(self):
        row = self.hub.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        self.assertEqual(row[0], str(len(store.MIGRATIONS)))
        tables = {r[0] for r in self.hub.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"sessions", "messages", "reads", "locks", "runs", "meta"} <= tables)

    def test_reopening_keeps_data_and_version(self):
        self.hub.post("a-claude", "kept")
        again = Hub(self.path, clock=self.clock)
        self.addCleanup(again.close)
        self.assertEqual([m["text"] for m in again.feed()], ["kept"])
        row = again.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        self.assertEqual(row[0], str(len(store.MIGRATIONS)))

    def test_messages_have_no_owner_notification_columns(self):
        cols = {r[1] for r in self.hub.db.execute("PRAGMA table_info(messages)")}
        self.assertEqual(cols, {"id", "at", "sender", "recipient", "project", "kind", "text", "ref", "mode"})

    def test_newer_schema_is_an_error(self):
        self.hub.db.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(len(store.MIGRATIONS) + 1),))
        with self.assertRaisesRegex(HubError, "newer than this plugin"):
            Hub(self.path, clock=self.clock)

    def test_failed_commit_leaves_no_open_transaction(self):
        real = self.hub.db
        self.hub.db = FailingCommit(real)
        with self.assertRaisesRegex(HubError, "database is busy"):
            self.hub.post("a-claude", "lost")
        self.assertFalse(real.in_transaction)
        self.hub.db = real
        self.assertEqual(self.hub.post("a-claude", "kept")["text"], "kept")
        self.assertEqual([m["text"] for m in self.hub.feed()], ["kept"])

    def test_locked_database_raises_busy_error(self):
        other = sqlite3.connect(str(self.path), isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        self.addCleanup(other.execute, "ROLLBACK")
        hub = Hub(self.path, clock=self.clock, busy_timeout=0.1)
        self.addCleanup(hub.close)
        with self.assertRaisesRegex(HubError, "database is busy, try again"):
            hub.post("a-claude", "x")


class SessionsTest(HubTestCase):
    def test_join_registers_and_updates_session_with_last_seen(self):
        s = self.hub.join("acme-app-claude", "claude", "acme", "ABC-1 build")
        self.assertEqual((s["name"], s["tool"], s["project"], s["task"]),
                         ("acme-app-claude", "claude", "acme", "ABC-1 build"))
        self.assertEqual(s["last_seen"], "2026-12-18T10:00:00+00:00")
        self.clock.tick(minutes=5)
        s = self.hub.join("acme-app-claude", "claude", task="ABC-2 review")
        self.assertEqual((s["project"], s["task"], s["last_seen"]),
                         ("acme", "ABC-2 review", "2026-12-18T10:05:00+00:00"))

    def test_join_rejects_bad_name_tool_and_reserved_all(self):
        with self.assertRaisesRegex(HubError, "tool"):
            self.hub.join("x-claude", "cursor")
        with self.assertRaisesRegex(HubError, "session name"):
            self.hub.join("bad name", "claude")
        with self.assertRaisesRegex(HubError, "all"):
            self.hub.join("all", "claude")

    def test_who_marks_online_away_and_lost_without_deleting(self):
        self.hub.join("a-claude", "claude")
        self.clock.tick(minutes=20)
        self.hub.join("b-codex", "codex")
        self.clock.tick(hours=2, minutes=1)
        self.hub.join("c-antigravity", "antigravity")
        rows = {s["name"]: s["presence"] for s in self.hub.sessions()}
        self.assertEqual(rows, {"a-claude": "lost", "b-codex": "lost", "c-antigravity": "online"})
        self.clock.at = T0 + timedelta(minutes=40)
        rows = {s["name"]: s["presence"] for s in self.hub.sessions()}
        self.assertEqual(rows["a-claude"], "away")

    def test_sessions_by_name_and_unknown_name(self):
        self.hub.join("a-claude", "claude")
        self.assertEqual([s["name"] for s in self.hub.sessions("a-claude")], ["a-claude"])
        with self.assertRaisesRegex(HubError, "no session"):
            self.hub.sessions("nobody")

    def test_status_sets_state_text_and_time_and_rejects_unknown_state(self):
        self.hub.join("a-claude", "claude")
        self.clock.tick(minutes=3)
        s = self.hub.set_status("a-claude", "blocked", "waiting for the API key, branch feat-push")
        self.assertEqual((s["state"], s["status"], s["status_at"]),
                         ("blocked", "waiting for the API key, branch feat-push", "2026-12-18T10:03:00+00:00"))
        self.assertEqual(self.hub.session("a-claude")["last_seen"], "2026-12-18T10:03:00+00:00")
        with self.assertRaisesRegex(HubError, "working"):
            self.hub.set_status("a-claude", "sleeping", "")

    def test_touch_creates_or_refreshes_the_session(self):
        self.hub.join("a-claude", "claude")
        self.clock.tick(minutes=7)
        self.hub.touch("a-claude")
        self.hub.touch("new-one")
        self.assertEqual(self.hub.session("a-claude")["last_seen"], "2026-12-18T10:07:00+00:00")
        self.assertEqual(self.hub.session("a-claude")["tool"], "claude")
        self.assertEqual(self.hub.session("new-one")["tool"], "other")
        with self.assertRaisesRegex(HubError, "session name"):
            self.hub.touch("bad name")

    def test_any_action_with_name_creates_unknown_session_as_other(self):
        self.hub.post("ghost-x", "hello")
        self.assertEqual(self.hub.session("ghost-x")["tool"], "other")


class MessagesTest(HubTestCase):
    def test_read_returns_unread_for_me_and_all_except_own_and_moves_cursor(self):
        self.hub.join("a-claude", "claude", "acme")
        self.hub.join("b-codex", "codex", "acme")
        self.hub.post("b-codex", "hello everyone")
        self.hub.post("b-codex", "for you", to="a-claude", kind="request", ref="ABC-1")
        self.hub.post("b-codex", "not for you", to="c-other")
        self.hub.post("a-claude", "mine")
        got = self.hub.read("a-claude")
        self.assertEqual(got["personal_unread"], 1)
        self.assertEqual([m["text"] for m in got["messages"]], ["hello everyone", "for you"])
        self.assertEqual(got["messages"][1]["ref"], "ABC-1")
        again = self.hub.read("a-claude")
        self.assertEqual((again["personal_unread"], again["messages"]), (0, []))

    def test_read_all_shows_already_read_history(self):
        self.hub.join("a-claude", "claude")
        self.hub.post("b-codex", "one")
        self.hub.read("a-claude")
        self.assertEqual([m["text"] for m in self.hub.read("a-claude", all_=True)["messages"]], ["one"])

    def test_project_filter_leaves_other_unread_and_personal_count_ignores_filter(self):
        self.hub.join("owner", "human")
        self.hub.post("b-codex", "about acme", project="acme")
        self.hub.post("b-codex", "about billing", project="billing")
        self.hub.post("b-codex", "personal", to="owner", project="billing")
        got = self.hub.read("owner", project="acme")
        self.assertEqual([m["text"] for m in got["messages"]], ["about acme"])
        self.assertEqual(got["personal_unread"], 1)
        self.assertEqual([m["text"] for m in self.hub.read("owner")["messages"]], ["about billing", "personal"])

    def test_broadcast_with_project_reaches_only_that_project_and_projectless_sessions(self):
        self.hub.join("a-claude", "claude", "acme")
        self.hub.join("h-claude", "claude", "billing")
        self.hub.join("owner", "human")
        self.hub.post("b-codex", "ABC-1 ready to deploy", project="acme", kind="event")
        self.assertEqual(len(self.hub.read("a-claude")["messages"]), 1)
        self.assertEqual(self.hub.read("h-claude")["messages"], [])
        self.assertEqual(self.hub.read("owner")["messages"][0]["kind"], "event")

    def test_new_session_does_not_get_old_broadcasts_but_gets_old_personal(self):
        self.hub.post("b-codex", "old broadcast")
        self.hub.post("b-codex", "waiting for you", to="late-claude")
        self.hub.join("late-claude", "claude")
        self.assertEqual([m["text"] for m in self.hub.read("late-claude")["messages"]], ["waiting for you"])

    def test_read_personal_marks_only_personal_messages_of_given_kinds(self):
        self.hub.post("b-codex", "broadcast", kind="question")
        self.hub.post("b-codex", "fyi", to="a-claude")
        self.hub.post("b-codex", "finished", to="a-claude", kind="done")
        got = self.hub.read_personal("a-claude", kinds=("done", "question"))
        self.assertEqual([m["text"] for m in got], ["finished"])
        self.assertEqual(self.hub.read_personal("a-claude", kinds=("done",)), [])
        self.assertEqual([m["text"] for m in self.hub.read_personal("a-claude")], ["fyi"])

    def test_post_validates_kind_and_empty_text(self):
        with self.assertRaisesRegex(HubError, "event"):
            self.hub.post("a-claude", "x", kind="spam")
        with self.assertRaisesRegex(HubError, "empty"):
            self.hub.post("a-claude", "   ")

    def test_post_returns_stored_message(self):
        m = self.hub.post("a-claude", "  deploy failed ", kind="alert", project="acme", ref="ABC-1")
        self.assertEqual(m, {"id": 1, "at": "2026-12-18T10:00:00+00:00", "sender": "a-claude", "recipient": "all",
                             "project": "acme", "kind": "alert", "text": "deploy failed", "ref": "ABC-1", "mode": "queue"})
        self.assertEqual(self.hub.message(1), m)
        self.assertEqual(self.hub.last_id(), 1)

    def test_feed_since_and_project(self):
        a = self.hub.post("a-claude", "1", project="p1")
        self.hub.post("a-claude", "2", project="p2")
        self.hub.post("a-claude", "3", project="p1")
        self.assertEqual([m["text"] for m in self.hub.feed(since=a["id"])], ["2", "3"])
        self.assertEqual([m["text"] for m in self.hub.feed(project="p1")], ["1", "3"])
        self.assertEqual([m["text"] for m in self.hub.feed(limit=2)], ["2", "3"])

    def test_snapshot_has_messages_sessions_locks_and_last_id(self):
        self.hub.join("a-claude", "claude")
        self.hub.claim("a-claude", "ticket:ABC-1")
        m = self.hub.post("a-claude", "taken")
        snap = self.hub.snapshot()
        self.assertTrue({"messages", "sessions", "locks", "last_id"} <= set(snap))
        self.assertEqual(snap["last_id"], m["id"])
        self.assertEqual([x["text"] for x in snap["messages"]], ["taken"])
        self.assertEqual([s["name"] for s in snap["sessions"]], ["a-claude"])
        self.assertEqual([lk["key"] for lk in snap["locks"]], ["ticket:ABC-1"])
        self.assertEqual(self.hub.snapshot(since=m["id"])["messages"], [])


class LocksTest(HubTestCase):
    def test_claim_busy_lock_fails_with_owner_and_expiry(self):
        self.hub.claim("a-claude", "ticket:ABC-1", note="build")
        with self.assertRaises(HubBusy) as cm:
            self.hub.claim("b-codex", "ticket:ABC-1")
        self.assertIn("a-claude", str(cm.exception))
        self.assertIn("until", str(cm.exception))
        self.assertIn("build", str(cm.exception))

    def test_own_claim_extends_and_default_ttl_is_2h(self):
        lock = self.hub.claim("a-claude", "file:src/app.py")
        self.assertEqual(lock["expires_at"], "2026-12-18T12:00:00+00:00")
        self.clock.tick(hours=1)
        lock = self.hub.claim("a-claude", "file:src/app.py", ttl="30m", note="a bit more")
        self.assertEqual((lock["expires_at"], lock["note"]), ("2026-12-18T11:30:00+00:00", "a bit more"))
        self.assertEqual(lock["created_at"], "2026-12-18T10:00:00+00:00")

    def test_expired_lock_is_free(self):
        self.hub.claim("a-claude", "deploy:dev", ttl="30m")
        self.clock.tick(minutes=31)
        self.assertEqual(self.hub.locks(), [])
        self.assertEqual(self.hub.claim("b-codex", "deploy:dev")["owner"], "b-codex")

    def test_lock_of_lost_holder_is_free(self):
        self.hub.claim("a-claude", "ticket:ABC-1", ttl="1d")
        self.clock.tick(hours=3)
        lock = self.hub.claim("b-codex", "ticket:ABC-1")
        self.assertEqual((lock["owner"], lock["created_at"]), ("b-codex", "2026-12-18T13:00:00+00:00"))

    def test_lock_of_done_holder_is_free(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        self.hub.set_status("a-claude", "done", "merged")
        self.assertEqual(self.hub.claim("b-codex", "ticket:ABC-1")["owner"], "b-codex")

    def test_lock_of_away_holder_stays_busy(self):
        self.hub.claim("a-claude", "ticket:ABC-1", ttl="1d")
        self.clock.tick(hours=1)
        with self.assertRaises(HubBusy):
            self.hub.claim("b-codex", "ticket:ABC-1")

    def test_locks_of_lost_or_done_holders_are_marked_stale(self):
        self.hub.claim("a-claude", "ticket:ABC-1", ttl="1d")
        self.hub.claim("b-codex", "ticket:ABC-2", ttl="1d")
        self.hub.claim("c-claude", "ticket:ABC-3", ttl="1d")
        self.clock.tick(hours=3)
        self.hub.set_status("b-codex", "done", "merged")
        self.hub.touch("c-claude")
        marks = {lk["key"]: (lk["stale"], lk["stale_reason"]) for lk in self.hub.snapshot()["locks"]}
        self.assertEqual(marks, {"ticket:ABC-1": (True, "holder is lost"), "ticket:ABC-2": (True, "holder is done"),
                                 "ticket:ABC-3": (False, "")})

    def test_lock_key_needs_kind_and_id(self):
        for bad in ("", "ticket", "ticket:", ":ABC-1"):
            with self.assertRaisesRegex(HubError, "ticket:ABC-1"):
                self.hub.claim("a-claude", bad)

    def test_release_of_expired_lock_removes_its_row(self):
        self.hub.claim("a-claude", "deploy:dev", ttl="30m")
        self.clock.tick(minutes=31)
        with self.assertRaisesRegex(HubError, "not held"):
            self.hub.release("a-claude", "deploy:dev")
        self.assertEqual(self.hub.db.execute("SELECT COUNT(*) FROM locks").fetchone()[0], 0)

    def test_release_only_by_owner_or_force(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        with self.assertRaisesRegex(HubBusy, "a-claude"):
            self.hub.release("b-codex", "ticket:ABC-1")
        out = self.hub.release("b-codex", "ticket:ABC-1", force=True)
        self.assertEqual(out, {"released": "ticket:ABC-1", "owner": "a-claude", "forced": True})
        self.assertEqual(self.hub.locks(), [])
        with self.assertRaisesRegex(HubError, "not held"):
            self.hub.release("a-claude", "ticket:ABC-1")

    def test_ttl_parsing(self):
        self.assertEqual(store.parse_ttl("4h"), timedelta(hours=4))
        self.assertEqual(store.parse_ttl("30m"), timedelta(minutes=30))
        self.assertEqual(store.parse_ttl(None), timedelta(hours=2))
        self.assertEqual(store.parse_ttl(store.CLAIM_TTL), timedelta(hours=8))
        for bad in ("", "4x", "0m", "30d", "99999999999999999999d"):
            with self.assertRaises(HubError):
                store.parse_ttl(bad)

    def test_two_connections_see_the_same_lock(self):
        other = Hub(self.path, clock=self.clock)
        self.addCleanup(other.close)
        self.hub.claim("a-claude", "ticket:1")
        with self.assertRaisesRegex(HubBusy, "a-claude"):
            other.claim("b-codex", "ticket:1")
        self.assertEqual(self.hub.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")


class LinesTest(HubTestCase):
    def test_lines_name_sender_session_and_lock(self):
        self.hub.join("a-claude", "claude", "acme", "ABC-1")
        self.hub.set_status("a-claude", "working", "tests")
        m = self.hub.post("a-claude", "taken", to="owner", project="acme", ref="ABC-1")
        lock = self.hub.claim("a-claude", "ticket:ABC-1", note="build")
        self.assertIn("#1", store.message_line(m))
        self.assertIn("a-claude -> owner [acme] update: taken  (ABC-1)", store.message_line(m))
        line = store.session_line(self.hub.session("a-claude"))
        self.assertTrue(line.startswith("a-claude (claude) [acme] working · tests · ABC-1 — online"), line)
        self.assertTrue(store.lock_line(lock).startswith("ticket:ABC-1  a-claude until "), store.lock_line(lock))
        self.assertTrue(store.lock_line(lock).endswith(" — build"))

    def test_age_text(self):
        self.assertEqual([store.age_text(n) for n in (0, 5, 125, 3000)],
                         ["just now", "5 min ago", "2 h ago", "2 d ago"])


if __name__ == "__main__":
    unittest.main()


class DeliveryTest(HubTestCase):
    def test_post_stores_mode_and_rejects_unknown(self):
        self.assertEqual(self.hub.post("a-claude", "hi", to="b-claude", kind="request", mode="steer")["mode"], "steer")
        self.assertEqual(self.hub.post("a-claude", "hi", to="b-claude")["mode"], "queue")
        with self.assertRaisesRegex(HubError, 'mode "now": one of queue, steer, interrupt'):
            self.hub.post("a-claude", "hi", to="b-claude", mode="now")

    def test_interrupt_only_from_a_human_session(self):
        with self.assertRaisesRegex(HubError, "interrupt"):
            self.hub.post("orch-claude", "stop", to="w-claude", kind="request", mode="interrupt")
        self.hub.join("owner", "human")
        self.assertEqual(self.hub.post("owner", "stop", to="w-claude", kind="request", mode="interrupt")["mode"],
                         "interrupt")

    def test_take_personal_filters_kinds_and_modes_and_marks_read_with_time(self):
        q = self.hub.post("o-claude", "question", to="w-claude", kind="question", mode="steer")
        self.hub.post("o-claude", "later", to="w-claude", kind="request", mode="queue")
        self.hub.post("o-claude", "progress", to="w-claude", kind="update", mode="steer")
        got = self.hub.take_personal("w-claude", ("question", "request"), ("steer", "interrupt"))
        self.assertEqual([m["text"] for m in got], ["question"])
        self.assertEqual(self.hub.receipt(q["id"]), [{"session": "w-claude", "at": self.clock().isoformat()}])
        self.assertEqual([m["text"] for m in self.hub.take_personal("w-claude", ("question", "request"))], ["later"])
        self.assertEqual(self.hub.take_personal("w-claude", ("question", "request")), [])

    def test_take_personal_skips_own_and_broadcast_messages(self):
        self.hub.join("w-claude", "claude")
        self.hub.post("w-claude", "note to self", to="w-claude", kind="request")
        self.hub.post("o-claude", "everyone", to="all", kind="alert")
        self.assertEqual(self.hub.take_personal("w-claude", ("request", "alert")), [])

    def test_take_personal_with_nothing_waiting_takes_no_write_lock(self):
        import sqlite3
        other = sqlite3.connect(self.path, timeout=0.1, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        try:
            self.assertEqual(self.hub.take_personal("w-claude", ("request",)), [])
        finally:
            other.execute("ROLLBACK")

    def test_receipt_lists_readers_with_time(self):
        m = self.hub.post("o-claude", "for all", to="all", kind="alert")
        self.hub.join("a-claude", "claude")
        self.assertEqual(self.hub.receipt(m["id"]), [])
        self.hub.read("a-claude")
        self.assertEqual(self.hub.receipt(m["id"]), [])
        m2 = self.hub.post("o-claude", "personal", to="a-claude", kind="request")
        self.hub.read("a-claude")
        self.assertEqual([r["session"] for r in self.hub.receipt(m2["id"])], ["a-claude"])
        self.assertIsNotNone(self.hub.receipt(m2["id"])[0]["at"])

    def test_schema_2_database_migrates_to_3(self):
        import sqlite3
        path = self.path.parent / "old.db"
        db = sqlite3.connect(path)
        db.execute(store.META)
        for script in store.MIGRATIONS[:2]:
            for statement in store._statements(script):
                db.execute(statement)
        db.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '2')")
        db.execute("INSERT INTO messages (at, sender, recipient, kind, text) VALUES ('t', 'a', 'b', 'request', 'old')")
        db.execute("INSERT INTO reads (session, message_id) VALUES ('b', 1)")
        db.commit()
        db.close()
        h = Hub(path, clock=self.clock)
        self.addCleanup(h.close)
        self.assertEqual(h.message(1)["mode"], "queue")
        self.assertEqual(h.receipt(1), [{"session": "b", "at": None}])
