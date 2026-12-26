"""The far end of a connection: runs beside the workers of another computer and answers lines of JSON.

A request is `{"id", "method", "params"}`, an answer `{"id", "ok", "result"}` or `{"id", "ok", "error", "kind"}`."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import IO, Any

from asf_hub import dispatch, redact
from asf_hub.resources import NoRoom
from asf_hub.store import BUSY, Hub, HubBusy, HubError

from .hosts import HostConfig
from .local import LocalHost

PROTOCOL = 1
READS = ("state", "transcript", "check", "doctor", "sync", "bundle", "notes")
WRITES = ("tell", "stop", "dispatch", "post", "clone")
KEEP_SECONDS = 7 * 24 * 3600
WAIT_SECONDS = 170
THREADS = 8
SILENCE_SECONDS = 1800


class Journal:
    """What was asked and answered, so that a request repeated after a lost connection is not done twice."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        self._mine: set[str] = set()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, method TEXT NOT NULL, "
                       "at REAL NOT NULL, pid INTEGER NOT NULL, answer TEXT)")
            db.execute("DELETE FROM requests WHERE at < ?", (clock() - KEEP_SECONDS,))

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            yield db
        finally:
            db.close()

    def begin(self, request: str, method: str) -> tuple[dict | None, float | None]:
        """The answer given before, and the time a broken-off attempt began; (None, None) for a new request. A request
        that is still being done is waited for."""
        end = time.monotonic() + WAIT_SECONDS
        while True:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT at, pid, answer FROM requests WHERE id = ?", (request,)).fetchone()
                if row and row[2]:
                    db.execute("COMMIT")
                    return json.loads(row[2]), None
                busy = row and (request in self._mine or (row[1] != os.getpid() and dispatch.is_alive(row[1])))
                if not busy:
                    db.execute("INSERT INTO requests (id, method, at, pid) VALUES (?, ?, ?, ?) "
                               "ON CONFLICT(id) DO UPDATE SET pid = excluded.pid",
                               (request, method, self.clock(), os.getpid()))
                    self._mine.add(request)
                    db.execute("COMMIT")
                    return None, row[0] if row else None
                db.execute("COMMIT")
            if time.monotonic() > end:
                raise HubError(f"{method} is still being done on this computer")
            time.sleep(0.1)

    def finish(self, request: str, answer: dict) -> None:
        with self._db() as db:
            db.execute("UPDATE requests SET answer = ? WHERE id = ?", (json.dumps(answer), request))
        self._mine.discard(request)

    def leave(self, request: str) -> None:
        """Nothing was decided: a repeat looks at what is there and tries again."""
        with self._db() as db:
            db.execute("UPDATE requests SET pid = 0 WHERE id = ?", (request,))
        self._mine.discard(request)


def _failure(exc: Exception) -> dict:
    later = isinstance(exc, sqlite3.OperationalError) or str(exc) == BUSY
    kind = "later" if later else "room" if isinstance(exc, NoRoom) else "busy" if isinstance(exc, HubBusy) else \
        "hub" if isinstance(exc, HubError) else "internal"
    if kind == "internal":
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return {"ok": False, "error": redact.scrub(str(exc)) or type(exc).__name__, "kind": kind}


class Agent:
    """Answers requests over this computer's hub once `hello` has named the computer, its projects and its tools."""

    def __init__(self, journal: Journal, versions: dict[str, str], make_host: Callable[[HostConfig], Any] = LocalHost):
        self.journal, self.versions, self.make_host = journal, versions, make_host
        self.host: Any = None
        self.heard = time.monotonic()

    def answer(self, request: dict) -> dict:
        method, params, asked = request.get("method"), request.get("params"), str(request.get("id") or "")
        try:
            if not isinstance(params, dict):
                raise HubError("params must be an object")
            if method == "hello":
                body = {"ok": True, "result": self._hello(**params)}
            elif self.host is None:
                raise HubError("say hello first")
            elif method in READS:
                body = {"ok": True, "result": getattr(self.host, method)(**params)}
            elif method in WRITES:
                body = self._write(asked, method, params)
            else:
                raise HubError(f'no method "{method}"')
        except Exception as exc:  # one bad request must not end the connection of the others
            body = _failure(exc)
        return {"id": request.get("id"), **body}

    def _hello(self, protocol: int, name: str, projects: dict[str, str], tools: list[str],
               wanted: dict[str, str] | None = None, roots: list[str] | None = None) -> dict:
        if protocol == PROTOCOL:
            folders = {project: Path(folder).expanduser() for project, folder in projects.items()}
            self.host = self.make_host(HostConfig(name, folders, tools=tuple(tools), wanted=wanted or {},
                                                  roots=tuple(Path(root).expanduser() for root in roots or [])))
        return {"protocol": PROTOCOL, **self.versions}

    def _write(self, asked: str, method: str, params: dict) -> dict:
        """Does an action once: a repeat gets the first answer, or what a broken-off attempt has already done."""
        if not asked:
            raise HubError("an action needs an id")
        before, since = self.journal.begin(asked, method)
        if before is not None:
            return before
        try:
            done = self.host.done_since(method, params, since) if since is not None else None
            body = {"ok": True, "result": getattr(self.host, method)(**params) if done is None else done}
        except Exception as exc:  # the refusal is the answer, for a repeat too
            body = _failure(exc)
        if body.get("kind") == "later":
            self.journal.leave(asked)
        else:
            self.journal.finish(asked, body)
        return body


def serve(source: IO[str], sink: IO[str], agent: Agent) -> None:
    """Answers every line of `source` in its own thread until it ends; what has begun is finished."""
    lock = threading.Lock()

    def reply(line: str) -> None:
        try:
            request = json.loads(line)
        except ValueError:
            return
        if not isinstance(request, dict):
            return
        text = json.dumps(agent.answer(request))  # ASCII: half an emoji in a log does not fit into UTF-8
        with lock, contextlib.suppress(OSError, ValueError):  # the other side is gone: the journal keeps the answer
            sink.write(text + "\n")
            sink.flush()

    with ThreadPoolExecutor(THREADS) as pool:
        for line in source:
            agent.heard = time.monotonic()
            pool.submit(reply, line)


def _end_when_silent(agent: Agent) -> None:
    """The home machine asks every few seconds: after half an hour without a word the connection is dead."""
    while time.monotonic() - agent.heard < SILENCE_SECONDS:
        time.sleep(60)
    os._exit(0)


def run(versions: dict[str, str], journal: Path) -> None:
    """Serves this process's stdin and stdout; whatever else prints goes to stderr."""
    sink = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    os.environ.pop("CLAUDE_PROJECT_DIR", None)
    Hub().close()  # makes the database before requests come side by side
    agent = Agent(Journal(journal), versions)
    threading.Thread(target=_end_when_silent, args=(agent,), daemon=True).start()
    serve(sys.stdin, sink, agent)
