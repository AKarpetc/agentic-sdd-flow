"""Hub import: sessions, messages, reads, locks and runs copied from another hub database into this one."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, dispatch
from asf_hub.importer import import_db
from asf_hub.store import Hub, HubError

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)

SOURCE_SCHEMA = """
CREATE TABLE sessions (
    name TEXT PRIMARY KEY, tool TEXT NOT NULL, project TEXT NOT NULL DEFAULT '', task TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'idle', status TEXT NOT NULL DEFAULT '', status_at TEXT,
    created_at TEXT NOT NULL, last_seen TEXT NOT NULL, read_from INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL DEFAULT 'all',
    project TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'update', text TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '', notify INTEGER NOT NULL DEFAULT 0, telegram TEXT
);
CREATE TABLE reads (session TEXT NOT NULL, message_id INTEGER NOT NULL, PRIMARY KEY (session, message_id))
    WITHOUT ROWID;
CREATE TABLE locks (
    key TEXT PRIMARY KEY, owner TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, tool TEXT NOT NULL, orchestrator TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '', card TEXT NOT NULL DEFAULT '', key TEXT NOT NULL DEFAULT '', cwd TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '', report TEXT NOT NULL DEFAULT '', log TEXT NOT NULL DEFAULT '',
    argv TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'bg', state TEXT NOT NULL DEFAULT 'starting',
    supervisor_pid INTEGER, pid INTEGER, exit_code INTEGER, conversation TEXT, started_at TEXT NOT NULL, ended_at TEXT
);
"""


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def make_source(path: Path, schema: str = SOURCE_SCHEMA) -> None:
    """An older hub database: three sessions, messages 1, 2 and 5, two reads, a live and an expired lock, a run."""
    db = sqlite3.connect(str(path))
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(schema)
    at = iso(T0 - timedelta(hours=1))
    db.executemany("INSERT INTO sessions (name, tool, project, task, created_at, last_seen, read_from) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [("app-a-claude", "claude", "app", "ABC-1", at, at, 2),
                    ("app-b-codex", "codex", "app", "", at, at, 4),
                    ("app-c-claude", "claude", "", "", at, at, 0)])
    db.executemany("INSERT INTO messages (id, at, sender, recipient, kind, text, notify, telegram) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   [(1, at, "app-b-codex", "app-a-claude", "request", "take a look", 1, "42"),
                    (2, at, "app-a-claude", "all", "update", "started", 0, None),
                    (5, iso(T0 - timedelta(minutes=30)), "app-a-claude", "all", "done", "finished", 0, None)])
    db.executemany("INSERT INTO reads (session, message_id) VALUES (?, ?)",
                   [("app-a-claude", 1), ("app-b-codex", 5)])
    db.executemany("INSERT INTO locks (key, owner, created_at, expires_at, note) VALUES (?, ?, ?, ?, ?)",
                   [("ticket:ABC-1", "app-a-claude", at, iso(T0 + timedelta(hours=1)), "build"),
                    ("file:old.txt", "app-b-codex", at, iso(T0 - timedelta(minutes=5)), "")])
    db.execute("INSERT INTO runs (id, name, tool, orchestrator, cwd, log, argv, state, started_at) "
               "VALUES (7, 'app-a-claude', 'claude', 'owner', '/work/app', '/old/hub/runs/7.log', '[\"claude\"]', "
               "'done', ?)", (at,))
    db.commit()
    db.close()


def dump(path: Path) -> dict:
    """Every row of every hub table, for comparing a database before and after."""
    db = sqlite3.connect(str(path))
    try:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
                for t in ("sessions", "messages", "reads", "locks", "runs")}
    finally:
        db.close()


def fingerprint(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


class ImportTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.source = self.dir / "old" / "hub.db"
        self.source.parent.mkdir()
        make_source(self.source)
        self.target = self.dir / "new" / "hub.db"
        self.hub = Hub(self.target, clock=lambda: T0)
        self.addCleanup(self.hub.close)
        self.hub.join("app-b-codex", "codex", "kept")
        self.hub.post("owner", "already here")

    def ids_by_text(self) -> dict[str, int]:
        return {r["text"]: r["id"] for r in self.hub.db.execute("SELECT id, text FROM messages")}


class ImportTest(ImportTestCase):
    def test_import_copies_all_tables(self):
        counts = import_db(self.hub, self.source)
        self.assertEqual(counts, {"sessions": {"added": 2, "skipped": 1}, "messages": {"added": 3, "skipped": 0},
                                  "reads": {"added": 2, "skipped": 0}, "locks": {"added": 1, "skipped": 1},
                                  "runs": {"added": 1, "skipped": 0}})
        self.assertEqual(self.hub.session("app-b-codex")["project"], "kept")
        self.assertEqual(self.hub.session("app-a-claude")["task"], "ABC-1")
        self.assertEqual([m["text"] for m in self.hub.feed()], ["already here", "take a look", "started", "finished"])
        request = self.hub.message(self.ids_by_text()["take a look"])
        self.assertEqual((request["sender"], request["recipient"], request["kind"]),
                         ("app-b-codex", "app-a-claude", "request"))
        self.assertNotIn("notify", request)
        self.assertEqual([(lk["key"], lk["owner"], lk["note"]) for lk in self.hub.locks()],
                         [("ticket:ABC-1", "app-a-claude", "build")])
        run = dict(self.hub.db.execute("SELECT * FROM runs").fetchone())
        self.assertEqual((run["name"], run["state"], run["log"], run["cwd"]),
                         ("app-a-claude", "done", "/old/hub/runs/7.log", "/work/app"))

    def test_import_twice_adds_nothing(self):
        import_db(self.hub, self.source)
        before = dump(self.target)
        counts = import_db(self.hub, self.source)
        self.assertEqual(counts, {"sessions": {"added": 0, "skipped": 3}, "messages": {"added": 0, "skipped": 3},
                                  "reads": {"added": 0, "skipped": 2}, "locks": {"added": 0, "skipped": 2},
                                  "runs": {"added": 0, "skipped": 1}})
        self.assertEqual(dump(self.target), before)

    def test_reads_follow_renumbered_messages(self):
        import_db(self.hub, self.source)
        ids = self.ids_by_text()
        self.assertEqual(ids["already here"], 1)
        reads = self.hub.db.execute("SELECT session, message_id FROM reads ORDER BY session").fetchall()
        self.assertEqual([tuple(r) for r in reads], [("app-a-claude", ids["take a look"]),
                                                     ("app-b-codex", ids["finished"])])
        marks = dict(self.hub.db.execute("SELECT name, read_from FROM sessions").fetchall())
        self.assertEqual(marks["app-a-claude"], ids["started"])
        self.assertEqual(marks["app-c-claude"], 0)
        self.assertEqual(self.hub.read("app-a-claude")["messages"], [])

    def test_watermark_between_old_ids_maps_to_the_newest_message_below_it(self):
        self.hub.db.execute("DELETE FROM sessions WHERE name = 'app-b-codex'")
        import_db(self.hub, self.source)
        mark = self.hub.db.execute("SELECT read_from FROM sessions WHERE name = 'app-b-codex'").fetchone()[0]
        self.assertEqual(mark, self.ids_by_text()["started"])

    def test_source_is_untouched(self):
        before = fingerprint(self.source)
        import_db(self.hub, self.source)
        self.assertEqual(fingerprint(self.source), before)

    def test_dry_run_writes_nothing(self):
        before = dump(self.target)
        counts = import_db(self.hub, self.source, dry_run=True)
        self.assertEqual(counts["messages"], {"added": 3, "skipped": 0})
        self.assertEqual(counts["sessions"], {"added": 2, "skipped": 1})
        self.assertEqual(dump(self.target), before)
        self.assertEqual(import_db(self.hub, self.source), counts)

    def test_missing_source_columns_get_defaults(self):
        source = self.dir / "bare.db"
        db = sqlite3.connect(str(source))
        db.executescript("CREATE TABLE sessions (name TEXT PRIMARY KEY, tool TEXT, created_at TEXT, last_seen TEXT);"
                         "CREATE TABLE messages (id INTEGER PRIMARY KEY, at TEXT, sender TEXT, text TEXT);")
        db.execute("INSERT INTO sessions VALUES ('x-claude', 'claude', ?, ?)", (iso(T0), iso(T0)))
        db.execute("INSERT INTO messages VALUES (3, ?, 'x-claude', 'hello')", (iso(T0),))
        db.commit()
        db.close()
        counts = import_db(self.hub, source)
        self.assertEqual(counts["locks"], {"added": 0, "skipped": 0})
        hello = self.hub.message(self.ids_by_text()["hello"])
        self.assertEqual((hello["recipient"], hello["kind"], hello["project"], hello["ref"]), ("all", "update", "", ""))
        self.assertEqual(self.hub.session("x-claude")["state"], "idle")

    def test_not_a_hub_database_is_an_error_naming_the_path(self):
        other = self.dir / "other.db"
        db = sqlite3.connect(str(other))
        db.execute("CREATE TABLE sessions (name TEXT)")
        db.close()
        text = self.dir / "notes.txt"
        text.write_text("not a database at all, just some text that is long enough" * 4)
        for path in (other, text, self.dir / "missing.db"):
            with self.subTest(path=path.name):
                with self.assertRaises(HubError) as ctx:
                    import_db(self.hub, path)
                self.assertIn(str(path), str(ctx.exception))
        self.assertFalse((self.dir / "missing.db").exists())

    def test_source_without_a_required_column_is_an_error_naming_it(self):
        source = self.dir / "textless.db"
        db = sqlite3.connect(str(source))
        db.executescript(SOURCE_SCHEMA.replace("text TEXT NOT NULL,", ""))
        db.close()
        before = dump(self.target)
        with self.assertRaises(HubError) as ctx:
            import_db(self.hub, source)
        self.assertIn("messages.text", str(ctx.exception))
        self.assertEqual(dump(self.target), before)

    def test_a_failing_row_leaves_the_target_unchanged(self):
        source = self.dir / "broken.db"
        make_source(source, SOURCE_SCHEMA.replace("argv TEXT NOT NULL", "argv TEXT"))
        db = sqlite3.connect(str(source))
        db.execute("UPDATE runs SET argv = NULL")
        db.commit()
        db.close()
        before = dump(self.target)
        with self.assertRaises(HubError) as ctx:
            import_db(self.hub, source)
        self.assertIn("runs", str(ctx.exception))
        self.assertEqual(dump(self.target), before)

    def test_a_live_run_is_imported_as_lost_without_pids_and_cannot_be_stopped(self):
        db = sqlite3.connect(str(self.source))
        db.executemany("INSERT INTO runs (name, tool, orchestrator, cwd, argv, state, supervisor_pid, pid, started_at) "
                       "VALUES (?, 'claude', 'owner', '/work/app', '[]', ?, 555, ?, ?)",
                       [("app-w-claude", "running", os.getpid(), iso(T0)),
                        ("app-v-claude", "starting", None, iso(T0))])
        db.commit()
        db.close()
        import_db(self.hub, self.source)
        rows = {r["name"]: dict(r) for r in self.hub.db.execute("SELECT * FROM runs")}
        for name in ("app-w-claude", "app-v-claude"):
            self.assertEqual((rows[name]["state"], rows[name]["pid"], rows[name]["supervisor_pid"]),
                             ("lost", None, None))
        self.assertEqual(rows["app-a-claude"]["state"], "done")
        self.hub.join("owner", "human")
        killed: list[tuple[int, int]] = []
        with self.assertRaisesRegex(HubError, "not running"):
            dispatch.stop(self.hub, "app-w-claude", "owner", killer=lambda *a: killed.append(a))
        self.assertEqual(killed, [])

    def test_naive_lock_expiry_is_utc_and_a_malformed_one_is_skipped(self):
        db = sqlite3.connect(str(self.source))
        db.executemany("INSERT INTO locks (key, owner, created_at, expires_at) VALUES (?, 'app-a-claude', ?, ?)",
                       [("file:naive.txt", iso(T0), (T0 + timedelta(hours=1)).replace(tzinfo=None).isoformat()),
                        ("file:naive-old.txt", iso(T0), (T0 - timedelta(hours=1)).replace(tzinfo=None).isoformat()),
                        ("file:bad.txt", iso(T0), "tomorrow")])
        db.commit()
        db.close()
        counts = import_db(self.hub, self.source)
        self.assertEqual(counts["locks"], {"added": 2, "skipped": 3})
        self.assertEqual(sorted(lk["key"] for lk in self.hub.locks()), ["file:naive.txt", "ticket:ABC-1"])



class ImportCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.dir / "hub")})
        env.start()
        self.addCleanup(env.stop)
        self.source = self.dir / "old.db"
        make_source(self.source)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_import_prints_a_line_per_table(self):
        code, out, err = self.run_cli("import", str(self.source))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), ["sessions: added 3, skipped 0", "messages: added 3, skipped 0",
                                            "reads: added 2, skipped 0", "locks: added 0, skipped 2",
                                            "runs: added 1, skipped 0"])

    def test_dry_run_json_prints_the_counts_and_keeps_the_hub_empty(self):
        code, out, _ = self.run_cli("import", str(self.source), "--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["runs"], {"added": 1, "skipped": 0})
        self.assertEqual(json.loads(self.run_cli("runs", "--json")[1]), [])

    def test_not_a_hub_database_exits_1_with_the_path(self):
        code, out, err = self.run_cli("import", str(self.dir / "missing.db"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("missing.db", err)


if __name__ == "__main__":
    unittest.main()
