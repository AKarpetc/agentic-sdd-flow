"""Hub store: sessions of agents and the owner, messages with read marks, statuses and locks in SQLite.

The database runs in WAL mode: the CLI, the page and the agents' MCP processes write to it at the same time."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = ("claude", "antigravity", "codex", "human", "other")
KINDS = ("update", "question", "request", "done", "alert", "event")
STATES = ("working", "blocked", "waiting", "idle", "done")
MODES = ("queue", "steer", "interrupt")
RESUME = "resume"
ALL, OWNER = "all", "owner"
SYSTEM = "asf-hub"
ONLINE, LOST = timedelta(minutes=15), timedelta(hours=2)
DEFAULT_TTL, MAX_TTL = timedelta(hours=2), timedelta(days=7)
CLAIM_TTL = "8h"
FEED_LIMIT, FEED_SINCE_LIMIT, READ_LIMIT, HISTORY_LIMIT = 30, 500, 200, 50
MAX_TEXT, MAX_FIELD, MAX_PROJECT, MAX_STATUS = 4000, 200, 60, 500
BUSY = "database is busy, try again"
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
TTL_RE = re.compile(r"(\d+)\s*([smhd])\Z")
TTL_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}
KEY_EXAMPLES = "ticket:ABC-1, file:<path>, deploy:<env>"

META = "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
# NOTES and SCHEDULES stay outside MIGRATIONS: a session still on an older plugin refuses a newer schema version, but not a
# table it does not know.
NOTES = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL,
    homes TEXT NOT NULL DEFAULT '[]',
    ref TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    links TEXT NOT NULL DEFAULT '[]',
    author TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    archived_at TEXT
)"""
SCHEDULES = """
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL,
    project TEXT NOT NULL,
    root TEXT NOT NULL,
    repo TEXT NOT NULL,
    tool TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    worktree INTEGER NOT NULL DEFAULT 0,
    base TEXT NOT NULL DEFAULT 'HEAD',
    task TEXT NOT NULL,
    days TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL,
    late TEXT NOT NULL,
    next_at TEXT,
    last_due TEXT,
    last_run INTEGER,
    outcome TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    created_at TEXT NOT NULL
)"""

MIGRATIONS: list[str] = [
    """
CREATE TABLE IF NOT EXISTS sessions (
    name TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    task TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'idle',
    status TEXT NOT NULL DEFAULT '',
    status_at TEXT,
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    read_from INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL DEFAULT 'all',
    project TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'update',
    text TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_hub_messages_recipient ON messages (recipient, id);
CREATE TABLE IF NOT EXISTS reads (
    session TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (session, message_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS locks (
    key TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    tool TEXT NOT NULL,
    orchestrator TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    card TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL DEFAULT '',
    cwd TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    report TEXT NOT NULL DEFAULT '',
    log TEXT NOT NULL DEFAULT '',
    argv TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'bg',
    state TEXT NOT NULL DEFAULT 'starting',
    supervisor_pid INTEGER,
    pid INTEGER,
    exit_code INTEGER,
    conversation TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
""",
    """
ALTER TABLE runs ADD COLUMN usage TEXT;
CREATE TABLE IF NOT EXISTS permissions (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    worker TEXT NOT NULL,
    orchestrator TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    card TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending',
    decided_by TEXT,
    asked_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS permissions_state ON permissions (state);
""",
    """
ALTER TABLE messages ADD COLUMN mode TEXT NOT NULL DEFAULT 'queue';
ALTER TABLE reads ADD COLUMN at TEXT;
""",
    """
CREATE TABLE IF NOT EXISTS effects (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    session TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    call_id TEXT
);
CREATE INDEX IF NOT EXISTS effects_call ON effects (call_id);
""",
]


class HubError(ValueError):
    """An error for a person or an agent: the CLI prints it to stderr, MCP returns it as isError."""


class HubBusy(HubError):
    """Another session holds the lock."""


def hub_dir() -> Path:
    """The hub data directory: $ASF_HUB_DIR, else ~/.agentic-sdd-flow/hub."""
    return Path(os.environ.get("ASF_HUB_DIR") or Path.home() / ".agentic-sdd-flow" / "hub")


def db_path() -> Path:
    """The hub database, hub.db in the hub data directory."""
    return hub_dir() / "hub.db"


def stored_version() -> int | None:
    """The schema version of the hub database, read without migrating it; None when there is no hub yet."""
    if not db_path().exists():
        return None
    db = sqlite3.connect(db_path().resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        row = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        db.close()
    return int(row[0]) if row else None


def parse_ttl(value: str | None) -> timedelta:
    """`2h`, `30m`, `90s`, `1d`; None is the 2-hour default, more than 7 days is an error."""
    if value is None:
        return DEFAULT_TTL
    m = TTL_RE.match(str(value).strip().lower())
    if not m or int(m.group(1)) <= 0:
        raise HubError(f'ttl "{value}": a number and a unit — 30m, 2h, 1d')
    too_long = HubError(f'ttl "{value}" is longer than 7 days')
    try:
        ttl = timedelta(**{TTL_UNITS[m.group(2)]: int(m.group(1))})
    except OverflowError:
        raise too_long from None
    if ttl > MAX_TTL:
        raise too_long
    return ttl


def check_name(name: str | None, what: str = "session name") -> str:
    """The stripped name when it fits NAME_RE and is not the reserved `all`; otherwise a HubError."""
    name = (name or "").strip()
    if name == ALL:
        raise HubError(f'"{ALL}" addresses everyone and cannot be a session')
    if not NAME_RE.match(name):
        raise HubError(f'{what} "{name}": letters, digits and ".-_", up to 64 characters — e.g. myapp-backend-claude')
    return name


def _check_key(key: str | None) -> str:
    """The normalised lock key when it reads `<kind>:<id>`; otherwise a HubError with examples."""
    key = _field(key)
    kind, sep, ident = key.partition(":")
    if not (kind and sep and ident.strip()):
        raise HubError(f'lock key "{key}": use <kind>:<id> — {KEY_EXAMPLES}')
    return key


def _field(value: str | None, limit: int = MAX_FIELD) -> str:
    """One line of text with collapsed whitespace, cut to `limit`."""
    return " ".join(str(value or "").split())[:limit]


def _iso(dt: datetime) -> str:
    """A UTC ISO timestamp to the second."""
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _is_busy(exc: sqlite3.OperationalError) -> bool:
    """True when sqlite reports the database as locked or busy."""
    text = str(exc).lower()
    return "locked" in text or "busy" in text


@contextmanager
def _busy_guard() -> Iterator[None]:
    """A locked database becomes a HubError the CLI and MCP report as a plain message."""
    try:
        yield
    except sqlite3.OperationalError as exc:
        if _is_busy(exc):
            raise HubError(BUSY) from exc
        raise


def _statements(script: str) -> list[str]:
    """Splits a migration script into complete SQL statements."""
    out, buf = [], ""
    for part in script.split(";"):
        buf += part + ";"
        if sqlite3.complete_statement(buf):
            if buf.strip(" \t\r\n;"):
                out.append(buf.strip())
            buf = ""
    return out


def local_time(iso: str | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """An ISO UTC timestamp in the local time zone; empty for None."""
    return datetime.fromisoformat(iso).astimezone().strftime(fmt) if iso else ""


def age_text(minutes: int) -> str:
    """Minutes since last seen as a short phrase: `just now`, `5 min ago`, `3 h ago`, `2 d ago`."""
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} d ago"


class Hub:
    """One connection to the hub database; every write runs in its own short transaction."""

    def __init__(self, path: Path | None = None, clock: Callable[[], datetime] | None = None,
                 busy_timeout: float = 10.0):
        path = path or db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.db = sqlite3.connect(str(path), timeout=busy_timeout, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            with _busy_guard():
                self.db.execute(f"PRAGMA busy_timeout = {int(busy_timeout * 1000)}")
                self.db.execute("PRAGMA journal_mode = WAL")
                self._migrate()
        except BaseException:
            self.db.close()
            raise

    def close(self) -> None:
        """Closes the connection."""
        self.db.close()

    def _schema_version(self) -> int:
        """The applied migration count from `meta`; 0 for a new database."""
        row = self.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return int(row[0]) if row else 0

    def _migrate(self) -> None:
        """Applies the pending MIGRATIONS in one write transaction; a current database takes no write lock."""
        self.db.execute(META)
        self.db.execute(NOTES)
        self.db.execute(SCHEDULES)
        if self._schema_version() == len(MIGRATIONS):
            return
        with self._tx() as db:
            version = self._schema_version()
            if version > len(MIGRATIONS):
                raise HubError(f"hub database schema {version} is newer than this plugin ({len(MIGRATIONS)}); "
                               "update the plugin")
            for script in MIGRATIONS[version:]:
                for statement in _statements(script):
                    db.execute(statement)
            db.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(len(MIGRATIONS)),))

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """A write under BEGIN IMMEDIATE: checking and taking a lock cannot be split by another session."""
        with _busy_guard():
            self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            with _busy_guard():
                self.db.execute("COMMIT")
        except BaseException:
            self._rollback()
            raise

    def _rollback(self) -> None:
        """Ends an open transaction so a long-lived connection stays usable after a failed write."""
        if self.db.in_transaction:
            self.db.execute("ROLLBACK")

    def _now(self) -> str:
        """The injected clock as a UTC ISO timestamp."""
        return _iso(self.clock())

    # ---------- sessions ----------

    def session(self, name: str) -> dict | None:
        """The session with its presence and age, or None."""
        row = self.db.execute("SELECT * FROM sessions WHERE name = ?", (name,)).fetchone()
        return self._session_dict(row) if row else None

    def _ensure(self, db: sqlite3.Connection, name: str, tool: str | None = None) -> None:
        """The session exists and is seen now; a new one starts after the current broadcasts, so they are not unread."""
        now = self._now()
        last = db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
        db.execute("INSERT INTO sessions (name, tool, created_at, last_seen, read_from) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT(name) DO UPDATE SET last_seen = excluded.last_seen",
                   (name, tool or ("human" if name == OWNER else "other"), now, now, last))

    def touch(self, name: str) -> None:
        """Marks the session as seen now, creating it as `other` when it is new."""
        name = check_name(name)
        with self._tx() as db:
            self._ensure(db, name)

    def join(self, name: str, tool: str, project: str | None = None, task: str | None = None) -> dict:
        """Registers or updates a session; project and task change only when given."""
        name = check_name(name)
        if name == SYSTEM:
            raise HubError(f'"{SYSTEM}" is reserved for the hub itself: choose another session name')
        if tool not in TOOLS:
            raise HubError(f'tool "{tool}": one of {", ".join(TOOLS)}')
        with self._tx() as db:
            self._ensure(db, name, tool)
            db.execute("UPDATE sessions SET tool = ? WHERE name = ?", (tool, name))
            if project is not None:
                db.execute("UPDATE sessions SET project = ? WHERE name = ?", (_field(project, MAX_PROJECT), name))
            if task is not None:
                db.execute("UPDATE sessions SET task = ? WHERE name = ?", (_field(task), name))
        return self.session(name) or {}

    def set_status(self, name: str, state: str | None = None, status: str | None = None) -> dict:
        """Sets the session's state and status text; a None field keeps its value."""
        name = check_name(name)
        if state is not None and state not in STATES:
            raise HubError(f'state "{state}": one of {", ".join(STATES)}')
        with self._tx() as db:
            self._ensure(db, name)
            if state is not None or status is not None:
                db.execute("UPDATE sessions SET state = COALESCE(?, state), status = COALESCE(?, status), "
                           "status_at = ? WHERE name = ?",
                           (state, None if status is None else _field(status, MAX_STATUS), self._now(), name))
        return self.session(name) or {}

    def _presence(self, last_seen: str) -> tuple[timedelta, str]:
        """Idle time and presence: online under 15 min, lost over 2 h, away between."""
        idle = self.clock() - datetime.fromisoformat(last_seen)
        return idle, "online" if idle < ONLINE else "lost" if idle > LOST else "away"

    def _session_dict(self, row: sqlite3.Row) -> dict:
        """A session row without its read cursor, plus `presence` and `age_min`."""
        d = {k: row[k] for k in row.keys() if k != "read_from"}
        idle, d["presence"] = self._presence(row["last_seen"])
        d["age_min"] = max(0, int(idle.total_seconds() // 60))
        return d

    def sessions(self, name: str | None = None) -> list[dict]:
        """Every session, most recently seen first, or the one named; an unknown name is a HubError."""
        if name:
            row = self.session(check_name(name))
            if not row:
                raise HubError(f'no session "{name}"; list them with asf-hub who')
            return [row]
        rows = self.db.execute("SELECT * FROM sessions ORDER BY last_seen DESC, name").fetchall()
        return [self._session_dict(r) for r in rows]

    # ---------- messages ----------

    def post(self, name: str, text: str, to: str | None = None, project: str | None = None,
             kind: str | None = "update", ref: str | None = None, mode: str | None = "queue",
             system: bool = False) -> dict:
        """Stores a message to a session or to `all` and returns it.

        `mode` says when a running session gets it: `queue` at the turn's edge, `steer` at its next tool call,
        `interrupt` ends its turn — only from a human session or the hub itself (`system`)."""
        name = check_name(name)
        if name == SYSTEM and not system:
            raise HubError(f'"{SYSTEM}" is reserved for the hub itself: post under your own session name')
        to = ALL if not to or to == ALL else check_name(to, "recipient")
        kind = kind or "update"
        if kind not in KINDS:
            raise HubError(f'kind "{kind}": one of {", ".join(KINDS)}')
        mode = mode or "queue"
        if mode not in MODES:
            raise HubError(f'mode "{mode}": one of {", ".join(MODES)}')
        text = str(text or "").strip()[:MAX_TEXT]
        if not text:
            raise HubError("the message text is empty")
        with self._tx() as db:
            self._ensure(db, name)
            if mode == "interrupt" and name != SYSTEM and db.execute("SELECT tool FROM sessions WHERE name = ?",
                                                                     (name,)).fetchone()[0] != "human":
                raise HubError("only a human session may interrupt another session's turn; use mode steer")
            cur = db.execute("INSERT INTO messages (at, sender, recipient, project, kind, text, ref, mode) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (self._now(), name, to, _field(project, MAX_PROJECT), kind, text, _field(ref), mode))
            msg_id = cur.lastrowid
        return self.message(msg_id)

    def message(self, msg_id: int) -> dict:
        """The message with this id, or an empty dict."""
        row = self.db.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(row) if row else {}

    def feed(self, since: int = 0, project: str | None = None, limit: int = FEED_LIMIT) -> list[dict]:
        """The feed by ascending id: since > 0 gives everything newer (up to 500), otherwise the last `limit`."""
        where, args = ["id > ?"], [int(since or 0)]
        if project:
            where.append("project = ?")
            args.append(project)
        cond = " AND ".join(where)
        if since:
            rows = self.db.execute(f"SELECT * FROM messages WHERE {cond} ORDER BY id LIMIT {FEED_SINCE_LIMIT}",
                                   args).fetchall()
        else:
            rows = self.db.execute(f"SELECT * FROM (SELECT * FROM messages WHERE {cond} ORDER BY id DESC LIMIT ?) "
                                   "ORDER BY id", [*args, int(limit)]).fetchall()
        return [dict(r) for r in rows]

    def last_id(self) -> int:
        """The id of the newest message; 0 when there are none."""
        return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]

    def snapshot(self, since: int = 0, project: str | None = None) -> dict:
        """New messages, sessions, locks and the last id; `version` changes when there is something to redraw."""
        sessions, locks, last = self.sessions(), self.locks(), self.last_id()
        sig = [last, [(s["name"], s["state"], s["status"], s["task"], s["project"], s["presence"]) for s in sessions],
               [(lk["key"], lk["owner"], lk["expires_at"], lk["stale"]) for lk in locks]]
        version = hashlib.sha1(json.dumps(sig, ensure_ascii=False).encode()).hexdigest()[:16]
        return {"messages": self.feed(since, project), "sessions": sessions, "locks": locks, "last_id": last,
                "version": version}

    def read(self, name: str, all_: bool = False, project: str | None = None) -> dict:
        """Unread for the session (personal, and broadcasts to its project, except its own), marked as read.

        `personal_unread` counts unread personal messages regardless of the project filter; `all_` adds read history."""
        name = check_name(name)
        with self._tx() as db:
            self._ensure(db, name)
            me = db.execute("SELECT project, read_from FROM sessions WHERE name = ?", (name,)).fetchone()
            visible = ("(m.recipient = :me OR (m.recipient = 'all' AND m.id > :start AND "
                       "(m.project = '' OR :myproj = '' OR m.project = :myproj)))")
            unread = "NOT EXISTS (SELECT 1 FROM reads r WHERE r.session = :me AND r.message_id = m.id)"
            params = {"me": name, "start": me["read_from"], "myproj": me["project"], "p": project or ""}
            personal = db.execute(f"SELECT COUNT(*) FROM messages m WHERE m.recipient = :me AND m.sender != :me "
                                  f"AND {unread}", params).fetchone()[0]
            pfilter = " AND m.project = :p" if project else ""
            if all_:
                rows = db.execute(f"SELECT * FROM (SELECT m.* FROM messages m WHERE ({visible} OR m.sender = :me)"
                                  f"{pfilter} ORDER BY m.id DESC LIMIT {HISTORY_LIMIT}) ORDER BY id", params).fetchall()
            else:
                rows = db.execute(f"SELECT m.* FROM messages m WHERE {visible} AND m.sender != :me AND {unread}"
                                  f"{pfilter} ORDER BY m.id LIMIT {READ_LIMIT}", params).fetchall()
            db.executemany("INSERT OR IGNORE INTO reads (session, message_id, at) VALUES (?, ?, ?)",
                           [(name, r["id"], self._now()) for r in rows if r["sender"] != name])
        return {"personal_unread": personal, "messages": [dict(r) for r in rows]}

    def read_personal(self, name: str, kinds: tuple[str, ...] | None = None) -> list[dict]:
        """Unread personal messages of this session (no broadcasts), marked as read; `kinds` keeps only those kinds."""
        name = check_name(name)
        kinds = tuple(kinds or KINDS)
        marks = ", ".join("?" * len(kinds))
        with self._tx() as db:
            self._ensure(db, name)
            rows = db.execute("SELECT m.* FROM messages m WHERE m.recipient = ? AND m.sender != ? AND NOT EXISTS "
                              "(SELECT 1 FROM reads r WHERE r.session = ? AND r.message_id = m.id) "
                              f"AND m.kind IN ({marks}) ORDER BY m.id LIMIT {READ_LIMIT}",
                              (name, name, name, *kinds)).fetchall()
            db.executemany("INSERT OR IGNORE INTO reads (session, message_id, at) VALUES (?, ?, ?)",
                           [(name, r["id"], self._now()) for r in rows])
        return [dict(r) for r in rows]

    @staticmethod
    def _personal_sql(what: str, kinds: tuple[str, ...], modes: tuple[str, ...]) -> str:
        return (f"SELECT {what} FROM messages m WHERE m.recipient = ? AND m.sender != ? AND NOT EXISTS "
                "(SELECT 1 FROM reads r WHERE r.session = ? AND r.message_id = m.id) "
                f"AND m.kind IN ({', '.join('?' * len(kinds))}) AND m.mode IN ({', '.join('?' * len(modes))})")

    def count_personal(self, name: str, kinds: tuple[str, ...], modes: tuple[str, ...] | None = None) -> int:
        """How many unread personal messages of these kinds and modes are waiting; reads only."""
        name, modes = check_name(name), tuple(modes or MODES)
        return self.db.execute(self._personal_sql("COUNT(*)", kinds, modes),
                               (name, name, name, *kinds, *modes)).fetchone()[0]

    def take_personal(self, name: str, kinds: tuple[str, ...], modes: tuple[str, ...] | None = None,
                      limit: int = READ_LIMIT) -> list[dict]:
        """Unread personal messages of these kinds and modes from other sessions, oldest first, marked read in the
        same write; with nothing waiting it takes no write lock. Reading leaves the reader's last_seen alone."""
        if not self.count_personal(name, kinds, modes):
            return []
        name, modes = check_name(name), tuple(modes or MODES)
        with self._tx() as db:
            rows = db.execute(self._personal_sql("m.*", kinds, modes) + f" ORDER BY m.id LIMIT {int(limit)}",
                              (name, name, name, *kinds, *modes)).fetchall()
            db.executemany("INSERT OR IGNORE INTO reads (session, message_id, at) VALUES (?, ?, ?)",
                           [(name, r["id"], self._now()) for r in rows])
        return [dict(r) for r in rows]

    def requeue(self, name: str, msg_id: int) -> None:
        """The message waits, unread, for this session's next prompt: mode `resume`, which neither Stop nor the wake
        takes, so the turn it ended is not restarted."""
        name = check_name(name)
        with self._tx() as db:
            if db.execute("UPDATE messages SET mode = ? WHERE id = ? AND recipient = ?",
                          (RESUME, int(msg_id), name)).rowcount:
                db.execute("DELETE FROM reads WHERE session = ? AND message_id = ?", (name, int(msg_id)))

    def receipt(self, msg_id: int) -> list[dict]:
        """Who has read the message and when (None for reads recorded before read times were kept)."""
        return [{"session": r["session"], "at": r["at"]} for r in
                self.db.execute("SELECT session, at FROM reads WHERE message_id = ? ORDER BY at, session",
                                (int(msg_id),))]

    # ---------- locks ----------

    def _holder_gone(self, db: sqlite3.Connection, owner: str) -> bool:
        """A holder that is lost (unseen for over 2 h) or done no longer keeps its lock from others."""
        return bool(self._stale_reason(db, owner))

    def _stale_reason(self, db: sqlite3.Connection, owner: str) -> str:
        """Why the holder no longer keeps its lock (`holder is lost`, `holder is done`, `holder is unknown`), or ''."""
        row = db.execute("SELECT state, last_seen FROM sessions WHERE name = ?", (owner,)).fetchone()
        if not row:
            return "holder is unknown"
        if row["state"] == "done":
            return "holder is done"
        return "holder is lost" if self._presence(row["last_seen"])[1] == "lost" else ""

    def claim(self, name: str, key: str, ttl: str | None = None, note: str | None = None) -> dict:
        """Takes the lock or extends one's own; a live lock of another session is an error naming it and its expiry."""
        name, key = check_name(name), _check_key(key)
        span = parse_ttl(ttl)
        now = self.clock()
        with self._tx() as db:
            row = db.execute("SELECT * FROM locks WHERE key = ?", (key,)).fetchone()
            live = bool(row) and datetime.fromisoformat(row["expires_at"]) > now
            if live and row["owner"] != name and self._holder_gone(db, row["owner"]):
                live = False
            self._ensure(db, name)
            if live and row["owner"] != name:
                raise HubBusy(f'"{key}" is held by {row["owner"]} until {local_time(row["expires_at"])}'
                              + (f" ({row['note']})" if row["note"] else ""))
            created = row["created_at"] if live else _iso(now)
            keep_note = row["note"] if live and note is None else _field(note)
            db.execute("INSERT INTO locks (key, owner, created_at, expires_at, note) VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET owner = excluded.owner, created_at = excluded.created_at, "
                       "expires_at = excluded.expires_at, note = excluded.note",
                       (key, name, created, _iso(now + span), keep_note))
            return dict(db.execute("SELECT * FROM locks WHERE key = ?", (key,)).fetchone())

    def release(self, name: str, key: str, force: bool = False) -> dict:
        """Releases one's own lock, or another session's with `force`; an expired row is removed and reported."""
        name, key = check_name(name), _field(key)
        with self._tx() as db:
            self._ensure(db, name)
            row = db.execute("SELECT * FROM locks WHERE key = ?", (key,)).fetchone()
            held = bool(row) and datetime.fromisoformat(row["expires_at"]) > self.clock()
            if held and row["owner"] != name and not force:
                raise HubBusy(f'"{key}" is held by {row["owner"]}; release another session\'s lock with --force '
                              "(force: true)")
            db.execute("DELETE FROM locks WHERE key = ?", (key,))
        if not held:
            raise HubError(f'"{key}" is not held')
        return {"released": key, "owner": row["owner"], "forced": row["owner"] != name}

    def locks(self) -> list[dict]:
        """Unexpired locks by key; `stale` marks one whose holder is lost or done, so claim treats it as free."""
        rows = self.db.execute("SELECT * FROM locks WHERE expires_at > ? ORDER BY key", (self._now(),)).fetchall()
        out = []
        for r in rows:
            reason = self._stale_reason(self.db, r["owner"])
            out.append({**dict(r), "stale": bool(reason), "stale_reason": reason})
        return out


# ---------- terminal lines ----------

def message_line(m: dict) -> str:
    """One message as a terminal line."""
    where = f" [{m['project']}]" if m["project"] else ""
    ref = f"  ({m['ref']})" if m["ref"] else ""
    return f"#{m['id']} {local_time(m['at'])} {m['sender']} -> {m['recipient']}{where} {m['kind']}: {m['text']}{ref}"


def session_line(s: dict) -> str:
    """One session as a terminal line."""
    proj = f" [{s['project']}]" if s["project"] else ""
    task = f" · {s['task']}" if s["task"] else ""
    status = f" · {s['status']}" if s["status"] else ""
    return f"{s['name']} ({s['tool']}){proj} {s['state']}{status}{task} — {s['presence']}, {age_text(s['age_min'])}"


def lock_line(lk: dict) -> str:
    """One lock as a terminal line."""
    note = f" — {lk['note']}" if lk["note"] else ""
    return f"{lk['key']}  {lk['owner']} until {local_time(lk['expires_at'])}{note}"
