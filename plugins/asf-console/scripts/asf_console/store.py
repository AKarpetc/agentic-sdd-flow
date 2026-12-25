"""What the home machine remembers about workers of other machines and about the mail it has carried: console.db."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

FIELDS = ("name", "there", "host", "lock", "project", "branch", "base", "orchestrator", "card", "state", "run", "session",
          "launched_at", "renewed_at", "unlocked", "conflict", "collected")
SCHEMA = """
CREATE TABLE IF NOT EXISTS workers (
    name TEXT PRIMARY KEY, there TEXT NOT NULL, host TEXT NOT NULL, lock TEXT NOT NULL DEFAULT '', project TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '', base TEXT NOT NULL DEFAULT '', orchestrator TEXT NOT NULL DEFAULT '',
    card TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, run INTEGER, session TEXT NOT NULL DEFAULT '',
    launched_at REAL NOT NULL DEFAULT 0, renewed_at REAL NOT NULL DEFAULT 0, unlocked INTEGER NOT NULL DEFAULT 0,
    conflict TEXT NOT NULL DEFAULT '', collected TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS forwarded (
    host TEXT NOT NULL, message INTEGER NOT NULL, copy INTEGER, PRIMARY KEY (host, message));
CREATE TABLE IF NOT EXISTS finished (
    host TEXT NOT NULL, message INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY (host, message));
CREATE TABLE IF NOT EXISTS cursors (host TEXT NOT NULL, way TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY (host, way));
CREATE TABLE IF NOT EXISTS states (host TEXT PRIMARY KEY, state TEXT NOT NULL);
"""


class Store:
    """`workers.name` is the worker's name in the home hub, `there` the one on its machine; `state` is launching, live or
    ended. Every call opens the database for itself."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def worker(self, name: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM workers WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def find(self, host: str, there: str) -> dict | None:
        """The worker by its name on its machine."""
        with self._db() as db:
            row = db.execute("SELECT * FROM workers WHERE host = ? AND there = ?", (host, there)).fetchone()
        return dict(row) if row else None

    def add_finished(self, host: str, message: dict) -> None:
        """A `done` that waits for its branch; it is kept until the copy with the branch is posted."""
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO finished VALUES (?, ?, ?)", (host, message["id"], json.dumps(message)))

    def finished(self, host: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT body FROM finished WHERE host = ? ORDER BY message", (host,)).fetchall()
        return [json.loads(row["body"]) for row in rows]

    def drop_finished(self, host: str, message: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM finished WHERE host = ? AND message = ?", (host, message))

    def workers(self, host: str | None = None) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM workers WHERE ? IS NULL OR host = ?", (host, host)).fetchall()
        return [dict(row) for row in rows]

    def save(self, name: str, **values: object) -> None:
        """Adds the worker or changes the given fields; a new one needs `there`, `host` and `state`."""
        unknown = set(values) - set(FIELDS)
        if unknown:
            raise ValueError(f"no field {', '.join(sorted(unknown))}")
        with self._db() as db:
            changes = ", ".join(f"{field} = ?" for field in values)
            if db.execute(f"UPDATE workers SET {changes} WHERE name = ?", (*values.values(), name)).rowcount:
                return
            db.execute(f"INSERT INTO workers (name, {', '.join(values)}) VALUES (?{', ?' * len(values)})",
                       (name, *values.values()))

    def drop(self, name: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM workers WHERE name = ?", (name,))

    def cursor(self, host: str, way: str) -> int | None:
        """The last message carried from the host (`in`) or to it (`out`); in seconds, when the host was last heard
        (`heard`) and what is older than its hub begun anew (`since`)."""
        with self._db() as db:
            row = db.execute("SELECT id FROM cursors WHERE host = ? AND way = ?", (host, way)).fetchone()
        return row["id"] if row else None

    def set_cursor(self, host: str, way: str, message: int) -> None:
        with self._db() as db:
            db.execute("INSERT INTO cursors VALUES (?, ?, ?) ON CONFLICT(host, way) DO UPDATE SET id = excluded.id",
                       (host, way, message))

    def begin_copy(self, host: str, message: int) -> str:
        """`new`, `begun` when an earlier attempt may have posted the copy, or `done`."""
        with self._db() as db:
            if db.execute("INSERT OR IGNORE INTO forwarded VALUES (?, ?, NULL)", (host, message)).rowcount:
                return "new"
            row = db.execute("SELECT copy FROM forwarded WHERE host = ? AND message = ?", (host, message)).fetchone()
        return "begun" if row["copy"] is None else "done"

    def end_copy(self, host: str, message: int, copy: int) -> None:
        with self._db() as db:
            db.execute("UPDATE forwarded SET copy = ? WHERE host = ? AND message = ?", (copy, host, message))

    def forget_copies(self, host: str, after: int) -> None:
        """The machine's hub began anew: its message numbers come again."""
        with self._db() as db:
            db.execute("DELETE FROM forwarded WHERE host = ? AND message > ?", (host, after))

    def last_state(self, host: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT state FROM states WHERE host = ?", (host,)).fetchone()
        return json.loads(row["state"]) if row else None

    def keep_state(self, host: str, state: dict) -> None:
        """The last known state of the machine, shown after a restart while it is unreachable."""
        with self._db() as db:
            db.execute("INSERT INTO states VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET state = excluded.state",
                       (host, json.dumps(state)))
