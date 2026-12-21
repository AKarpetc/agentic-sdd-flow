"""Shared agent memory: facts in memory.db that every agent session reads, and candidates a consolidator decides on.

Agents only propose; the owner adds records directly; every change is an operation in the journal."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import redact

SCHEMA_VERSION = 1
KINDS = ("semantic", "episodic")
MAX_TEXT = 500
GIT_TIMEOUT = 2
TOO_LONG = f"one fact per record: at most {MAX_TEXT} characters"
SECRET = "secret-like text, not stored"

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY,
    repo TEXT NOT NULL DEFAULT '',
    repo_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by INTEGER,
    access_count INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS records_scope ON records (repo_id, repo, status);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY,
    repo TEXT NOT NULL DEFAULT '',
    repo_id TEXT NOT NULL DEFAULT '',
    session TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    norm TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    op_id INTEGER,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS candidates_state ON candidates (state, id);
CREATE TABLE IF NOT EXISTS ops (
    id INTEGER PRIMARY KEY,
    batch TEXT NOT NULL DEFAULT '',
    op TEXT NOT NULL,
    candidate_id INTEGER,
    record_id INTEGER,
    target_id INTEGER,
    before TEXT,
    after TEXT,
    reason TEXT NOT NULL DEFAULT '',
    by TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL,
    undone_at TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
    text, content='records', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS records_fts_ai AFTER INSERT ON records BEGIN
    INSERT INTO records_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS records_fts_ad AFTER DELETE ON records BEGIN
    INSERT INTO records_fts(records_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS records_fts_au AFTER UPDATE OF text ON records BEGIN
    INSERT INTO records_fts(records_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO records_fts(rowid, text) VALUES (new.id, new.text);
END;
"""
TRIGRAM = """
CREATE VIRTUAL TABLE IF NOT EXISTS records_tri USING fts5(text, content='records', content_rowid='id', tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS records_tri_ai AFTER INSERT ON records BEGIN
    INSERT INTO records_tri(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS records_tri_ad AFTER DELETE ON records BEGIN
    INSERT INTO records_tri(records_tri, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS records_tri_au AFTER UPDATE OF text ON records BEGIN
    INSERT INTO records_tri(records_tri, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO records_tri(rowid, text) VALUES (new.id, new.text);
END;
"""


class MemoryError(ValueError):
    """An error for a person or an agent: the CLI prints it, MCP returns it as isError."""


@dataclass(frozen=True)
class Scope:
    """A repository (`repo` name, `repo_id` root commit) or, with an empty `repo`, the user."""

    repo: str
    repo_id: str


def memory_dir() -> Path:
    """$ASF_MEMORY_DIR, else ~/.agentic-sdd-flow/memory."""
    return Path(os.environ.get("ASF_MEMORY_DIR") or Path.home() / ".agentic-sdd-flow" / "memory")


def normalize(text: str) -> str:
    """Case, spacing and trailing punctuation removed: the form duplicates are compared in."""
    return " ".join(str(text).casefold().split()).rstrip(".;:!")


def _git(cwd: str, *argv: str) -> str:
    try:
        out = subprocess.run(["git", "-C", cwd, *argv], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def _known_repo_id(repo: str) -> str:
    """The repo id recorded with this repository name, newest first; "" when the memory has none."""
    path = memory_dir() / "memory.db"
    if not path.exists():
        return ""
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=GIT_TIMEOUT)
        try:
            row = db.execute("SELECT repo_id FROM (SELECT repo_id, created_at AS at FROM records WHERE repo = ? "
                             "AND repo_id != '' UNION ALL SELECT repo_id, at FROM candidates WHERE repo = ? "
                             "AND repo_id != '') ORDER BY at DESC LIMIT 1", (repo, repo)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return ""
    return row[0] if row else ""


def scope_for(cwd: str | None, repo: str | None = None) -> Scope:
    """The `repo` argument, else $ASF_MEMORY_REPO, else the git repository of `cwd`; the user scope without any."""
    name = repo or os.environ.get("ASF_MEMORY_REPO")
    if name:
        return Scope(name, _known_repo_id(name))
    if not cwd:
        return Scope("", "")
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return Scope("", "")
    url = _git(cwd, "remote", "get-url", "origin").rstrip("/")
    name = re.split(r"[/:]", url)[-1].removesuffix(".git") if url else Path(top).name
    roots = _git(cwd, "rev-list", "--max-parents=0", "HEAD").splitlines()
    return Scope(name, roots[0] if roots else "")


def _scope_sql(scope: Scope) -> tuple[str, tuple]:
    if scope.repo_id:
        return "repo_id = ?", (scope.repo_id,)
    return "repo = ?", (scope.repo,)


class Memory:
    """One connection to memory.db; every write runs in its own short transaction."""

    def __init__(self, path: Path | None = None, clock: Callable[[], datetime] | None = None,
                 busy_timeout: float = 2.0):
        self.path = Path(path) if path else memory_dir() / "memory.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.db = sqlite3.connect(str(self.path), timeout=busy_timeout, isolation_level=None,
                                  check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.has_trigram = False
        try:
            self.db.execute(f"PRAGMA busy_timeout = {int(busy_timeout * 1000)}")
            self.db.execute("PRAGMA journal_mode = WAL")
            self._migrate()
        except BaseException:
            self.db.close()
            raise

    def close(self) -> None:
        self.db.close()

    def _migrate(self) -> None:
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = self.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        version = int(row[0]) if row else 0
        if version > SCHEMA_VERSION:
            raise MemoryError(f"memory database schema {version} is newer than this plugin ({SCHEMA_VERSION}); "
                              "update the plugin")
        if version < SCHEMA_VERSION:
            self.db.executescript("BEGIN;" + SCHEMA + "INSERT OR REPLACE INTO meta VALUES ('schema_version', "
                                  f"'{SCHEMA_VERSION}'); COMMIT;")
        try:
            self.db.executescript(TRIGRAM)
            self.has_trigram = True
        except sqlite3.OperationalError:
            self.has_trigram = False

    def _now(self) -> str:
        return self.clock().isoformat()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction, taken at once so a busy database fails fast."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def journal(self, op: str, by: str, reason: str, *, batch: str = "", candidate_id: int | None = None,
                record_id: int | None = None, target_id: int | None = None, before: dict | None = None,
                after: dict | None = None) -> int:
        """Writes one operation; the caller's transaction, if any, covers it."""
        cur = self.db.execute(
            "INSERT INTO ops (batch, op, candidate_id, record_id, target_id, before, after, reason, by, at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (batch, op, candidate_id, record_id, target_id, json.dumps(before) if before is not None else None,
             json.dumps(after) if after is not None else None, reason, by, self._now()))
        return int(cur.lastrowid or 0)

    @staticmethod
    def _check(text: str, kind: str) -> str:
        if kind not in KINDS:
            raise MemoryError(f'kind "{kind}": one of {", ".join(KINDS)}')
        text = " ".join(str(text or "").split())
        if not text:
            raise MemoryError("the fact is empty")
        return text

    def propose(self, text: str, kind: str, reason: str, scope: Scope, session: str = "", tool: str = "",
                confidence: float = 0.7) -> dict:
        """Queues a candidate for the consolidator; a secret or an over-long text is rejected and not stored."""
        text = self._check(text, kind)
        why = SECRET if redact.contains_secret(text) or redact.contains_secret(reason or "") else \
            TOO_LONG if len(text) > MAX_TEXT else ""
        if why:
            with self.tx():
                self.journal("REJECT", session or "agent", why)
            return {"state": "rejected", "id": None, "message": why}
        norm = normalize(text)
        where, args = _scope_sql(scope)
        with self.tx() as db:
            same = db.execute(f"SELECT id FROM candidates WHERE state = 'pending' AND norm = ? AND {where} "
                              "ORDER BY id LIMIT 1", (norm, *args)).fetchone()
            if same:
                return {"state": "duplicate", "id": same[0], "message": f"already queued #{same[0]}"}
            cur = db.execute("INSERT INTO candidates (repo, repo_id, session, tool, kind, text, norm, reason, "
                             "confidence, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (scope.repo, scope.repo_id, session, tool, kind, text, norm, str(reason or "")[:300],
                              min(max(float(confidence), 0.0), 1.0), self._now()))
        cid = int(cur.lastrowid or 0)
        return {"state": "queued", "id": cid, "message": f"queued #{cid}; the consolidator decides after the session"}

    def insert_record(self, text: str, kind: str, scope: Scope, source: str, confidence: float) -> int:
        """A new active record inside the caller's transaction."""
        cur = self.db.execute("INSERT INTO records (repo, repo_id, kind, text, source, confidence, created_at) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (scope.repo, scope.repo_id, kind, text, source, confidence, self._now()))
        return int(cur.lastrowid or 0)

    def add_owner(self, text: str, scope: Scope, kind: str = "semantic") -> dict:
        """The owner's record, active at once and out of the consolidator's reach."""
        text = self._check(text, kind)
        if redact.contains_secret(text):
            raise MemoryError(SECRET)
        if len(text) > MAX_TEXT:
            raise MemoryError(TOO_LONG)
        with self.tx():
            rid = self.insert_record(text, kind, scope, "owner", 1.0)
            self.journal("ADD", "owner", "added by the owner", record_id=rid, after=self.get(rid))
        return self.get(rid) or {}

    def get(self, record_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM records WHERE id = ?", (int(record_id),)).fetchone()
        return dict(row) if row else None

    def records(self, scope: Scope | None = None, status: str = "active") -> list[dict]:
        """Records with this status, of one scope or all, oldest first."""
        where, args = _scope_sql(scope) if scope else ("1", ())
        return [dict(r) for r in self.db.execute(f"SELECT * FROM records WHERE status = ? AND {where} ORDER BY id",
                                                 (status, *args))]

    def pending(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM candidates WHERE state = 'pending' ORDER BY id "
                                                 "LIMIT ?", (int(limit),))]

    def ops(self, limit: int = 50) -> list[dict]:
        """The journal, newest first."""
        return [dict(r) for r in self.db.execute("SELECT * FROM ops ORDER BY id DESC LIMIT ?", (int(limit),))]
