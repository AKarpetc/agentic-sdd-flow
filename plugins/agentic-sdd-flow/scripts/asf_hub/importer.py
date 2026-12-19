"""Hub import: copies sessions, messages, reads, locks and runs from another hub database into this one.

The source is opened read-only; the target changes in one transaction, so a failed import leaves it as it was."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .store import Hub, HubError

TABLES = ("sessions", "messages", "reads", "locks", "runs")
REQUIRED = ("sessions", "messages")


class _DryRun(Exception):
    """Rolls the import transaction back after the counts are taken."""


def _columns(db: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    """The column rows of `PRAGMA table_info` for a table."""
    return db.execute(f"PRAGMA table_info({table})").fetchall()


def _required(col: sqlite3.Row) -> bool:
    """A column a row cannot be inserted or matched without: a key, or NOT NULL with no default."""
    return col["name"] != "id" and (col["pk"] > 0 or (col["notnull"] and col["dflt_value"] is None))


def _read_source(source: Path, target: dict[str, list[sqlite3.Row]]) -> dict[str, list[dict]]:
    """Every row of the hub tables in the source, limited to the columns the target has."""
    try:
        db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise HubError(f"cannot open {source}: {exc}") from None
    db.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        missing = [t for t in REQUIRED if t not in tables]
        if missing:
            raise HubError(f"{source} is not a hub database: no {' or '.join(missing)} table")
        rows: dict[str, list[dict]] = {}
        for table in TABLES:
            if table not in tables:
                rows[table] = []
                continue
            have = [c["name"] for c in _columns(db, table)]
            lacking = [c["name"] for c in target[table] if _required(c) and c["name"] not in have]
            if lacking:
                raise HubError(f"{source} is not a hub database: no column {table}.{lacking[0]}")
            cols = [c["name"] for c in target[table] if c["name"] in have]
            order = " ORDER BY id" if "id" in have else ""
            rows[table] = [dict(r) for r in db.execute(f"SELECT {', '.join(cols)} FROM {table}{order}")]
        return rows
    except sqlite3.Error as exc:
        raise HubError(f"cannot read {source}: {exc}") from None
    finally:
        db.close()


def _insert(db: sqlite3.Connection, table: str, row: dict) -> int:
    """Inserts the row's columns; the omitted ones take the target's defaults."""
    cols = list(row)
    cur = db.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     [row[c] for c in cols])
    return cur.lastrowid


def _copy(h: Hub, db: sqlite3.Connection, rows: dict[str, list[dict]]) -> dict:
    """Adds the source rows that the target lacks and returns the counts per table."""
    counts = {t: {"added": 0, "skipped": 0} for t in TABLES}

    def tally(table: str, added: bool) -> None:
        counts[table]["added" if added else "skipped"] += 1

    known = {(r["at"], r["sender"], r["recipient"], r["text"]): r["id"]
             for r in db.execute("SELECT id, at, sender, recipient, text FROM messages")}
    new_ids: dict[int, int] = {}
    for m in rows["messages"]:
        old = m.pop("id", None)
        m.setdefault("recipient", "all")
        key = (m["at"], m["sender"], m["recipient"], m["text"])
        tally("messages", key not in known)
        if key not in known:
            known[key] = _insert(db, "messages", m)
        if old is not None:
            new_ids[old] = known[key]

    def remap(watermark: int) -> int:
        below = [old for old in new_ids if old <= watermark]
        return new_ids[max(below)] if below else 0

    names = {r[0] for r in db.execute("SELECT name FROM sessions")}
    for s in rows["sessions"]:
        tally("sessions", s["name"] not in names)
        if s["name"] not in names:
            s["read_from"] = remap(int(s.get("read_from") or 0))
            _insert(db, "sessions", s)
            names.add(s["name"])

    for r in rows["reads"]:
        new = new_ids.get(r["message_id"])
        added = new is not None and db.execute("INSERT OR IGNORE INTO reads (session, message_id) VALUES (?, ?)",
                                               (r["session"], new)).rowcount == 1
        tally("reads", added)

    now = h.clock()
    keys = {r[0] for r in db.execute("SELECT key FROM locks")}
    for lk in rows["locks"]:
        expires = _expiry(lk["expires_at"])
        added = lk["key"] not in keys and expires is not None and expires > now
        tally("locks", added)
        if added:
            _insert(db, "locks", lk)
            keys.add(lk["key"])

    started = {(r[0], r[1]) for r in db.execute("SELECT name, started_at FROM runs")}
    for run in rows["runs"]:
        run.pop("id", None)
        if run.get("state") in ("starting", "running"):
            # The source's processes are not this hub's to signal.
            run.update(state="lost", pid=None, supervisor_pid=None)
        key = (run["name"], run["started_at"])
        tally("runs", key not in started)
        if key not in started:
            _insert(db, "runs", run)
            started.add(key)
    return counts


def _expiry(value: object) -> datetime | None:
    """A lock's expiry as an aware time, naive taken as UTC; None when it is not an ISO timestamp."""
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def import_db(h: Hub, source: Path, dry_run: bool = False) -> dict:
    """Copies what the target lacks from `source` and returns `{table: {"added": n, "skipped": m}}`.

    Messages are renumbered and found again by (at, sender, recipient, text); `dry_run` counts and writes nothing."""
    target = {t: _columns(h.db, t) for t in TABLES}
    rows = _read_source(Path(source), target)
    counts: dict = {}
    try:
        with h._tx() as db:
            counts = _copy(h, db, rows)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    except sqlite3.IntegrityError as exc:
        raise HubError(f"cannot import {source}: {exc}; nothing was imported") from None
    return counts
