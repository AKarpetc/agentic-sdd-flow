"""Keeps the home hub in step with another machine: ticket locks, sessions, mail both ways and finished branches."""
from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

import asf_config
from asf_hub import dispatch
from asf_hub.store import BUSY, CLAIM_TTL, KINDS, MAX_TEXT, OWNER, STATES, SYSTEM, Hub, HubBusy, HubError

from .hosts import HostConfig
from .link import Disconnected, TryLater
from .store import Store

RENEW_SECONDS = 300
LAUNCH_SECONDS = 300
GIT_TIMEOUT = 120
BUSY_PAUSE, QUIET_PAUSE = 3.0, 15.0
MAX_NAME = 64
CLOCKS_APART = 120  # seconds the clocks of two machines may differ
KNOWN_BY = 200  # characters by which a copy already made is recognised


class Mirror:
    """One other machine. `step` is one round; `watch` repeats it in a thread."""

    def __init__(self, host: HostConfig, remote: Any, local: HostConfig, store: Store,
                 hub_factory: Callable[[], Hub] = Hub, clock: Callable[[], float] = time.time,
                 runner: dispatch.Runner = dispatch.subprocess_runner):
        self.host, self.remote, self.local, self.store = host, remote, local, store
        self.hub_factory, self.clock, self.runner = hub_factory, clock, runner
        self.launching: Counter[str] = Counter()  # launches and messages this process is waiting for
        self.starting = threading.Lock()  # one launch or resume at a time: the loser must not free the winner's ticket
        self.turn = threading.RLock()  # a look at a worker and a change of its state here do not mix
        self._step = threading.Lock()
        self._collect = threading.Lock()
        self._delivering: set[int] = set()
        self._wake = threading.Event()
        self._closed = False
        self._said = ""

    # ---------- the thread ----------

    def watch(self) -> None:
        threading.Thread(target=self._watch, name=f"mirror-{self.host.name}", daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    def _watch(self) -> None:
        while not self._closed:
            busy = True
            try:
                self.step()
                self._report("")
                busy = any(w["state"] != "ended" for w in self.store.workers(self.host.name))
            except Exception as exc:  # the next round tries again; the log keeps each new reason once
                self._report(str(exc) or type(exc).__name__)
            self._wake.wait(BUSY_PAUSE if busy else QUIET_PAUSE)
            self._wake.clear()

    def wake(self) -> None:
        self._wake.set()

    def _report(self, text: str) -> None:
        if text and text != self._said:
            print(f"{self.host.name}: {text}", file=sys.stderr, flush=True)
        self._said = text

    # ---------- one round ----------

    def step(self) -> None:
        """Locks first: they must hold while the machine is unreachable, and after a long sleep of this one."""
        with self._step:
            hub = self.hub_factory()
            began = self.clock()
            try:
                self._renew(hub)
                tracked = [w["there"] for w in self.store.workers(self.host.name) if w["state"] != "ended"]
                if self.store.cursor(self.host.name, "out") is None:
                    self.store.set_cursor(self.host.name, "out", hub.last_id())
                after = self.store.cursor(self.host.name, "in")
                got = self.remote.sync(after=after, names=tracked)
                self._follow(hub, got["workers"], tracked, began)
                since = self.store.cursor(self.host.name, "since") or 0
                for message in got["messages"]:
                    with self._apart(f"message #{message['id']}"):
                        if datetime.fromisoformat(message["at"]).timestamp() >= since:
                            self._bring(hub, message)
                    self.store.set_cursor(self.host.name, "in", message["id"])
                anew = got["cursor"] < (after or 0)
                if anew:  # that hub counts from one again, or came back from a backup: _copy knows what it has carried
                    self.store.forget_copies(self.host.name, 0)
                    self.store.set_cursor(self.host.name, "since", self.store.cursor(self.host.name, "heard") or 0)
                self.store.set_cursor(self.host.name, "in", 0 if anew else got["cursor"])
                self.store.set_cursor(self.host.name, "heard", int(began) - CLOCKS_APART)
                self._deliver()
                self._send(hub)
            finally:
                hub.close()

    def _renew(self, hub: Hub) -> None:
        now = self.clock()
        for worker in self.store.workers(self.host.name):
            if worker["state"] != "ended" and now - worker["renewed_at"] >= RENEW_SECONDS:
                with self._apart(worker["name"]):
                    self._lock(hub, worker)

    @contextmanager
    def _apart(self, what: str) -> Iterator[None]:
        """One worker or message that cannot be taken is told in the log and must not stop the others."""
        try:
            yield
        except (Disconnected, TryLater):
            raise
        except (HubError, ValueError, KeyError, TypeError) as exc:
            if str(exc) == BUSY:
                raise
            print(f"{self.host.name}: {what}: {exc}", file=sys.stderr, flush=True)

    def _lock(self, hub: Hub, worker: dict) -> None:
        """Takes or extends the ticket's lock; a ticket somebody else holds is told once."""
        name = worker["name"]
        if worker["unlocked"] or not worker["lock"]:
            return
        try:
            hub.claim(name, worker["lock"], CLAIM_TTL, f"worker on {self.host.name}")
            self.store.save(name, renewed_at=self.clock(), conflict="")
        except HubBusy as exc:
            if not worker["conflict"]:
                self._alert(hub, worker, f"{name} works on {self.host.name}, but {exc}: two workers have one ticket")
            self.store.save(name, renewed_at=self.clock(), conflict=str(exc))

    def _unlock(self, hub: Hub, worker: dict) -> None:
        held = next((lock for lock in hub.locks() if lock["key"] == worker["lock"]), None)
        if held and held["owner"] == worker["name"]:
            hub.release(worker["name"], worker["lock"])

    def _alert(self, hub: Hub, worker: dict, text: str) -> None:
        hub.post(SYSTEM, text, to=worker["orchestrator"] or OWNER, project=worker["project"], kind="alert",
                 ref=worker["card"], mode="steer", system=True)

    def home_name(self, there: str) -> str:
        """The worker's name in this hub, one for each name there. A worker launched there by hand gets `.pc`, one
        launched from here ends with `-pc` already; workers of this machine have neither."""
        name = there if there.endswith(f"-{self.host.name}") else f"{there}.{self.host.name}"
        if len(name) <= MAX_NAME:
            return name
        tail = f"-{hashlib.sha1(there.encode()).hexdigest()[:8]}.{self.host.name}"
        return name[:MAX_NAME - len(tail)] + tail

    def adopt(self, there: str) -> dict:
        """Takes up a worker of that machine that this one has not followed yet."""
        for seen in self.remote.sync(after=None, names=[there])["workers"]:
            if seen["name"] == there:
                self._add(seen, "live" if seen["live"] else "ended")
        row = self.store.find(self.host.name, there)
        if row is None:
            raise HubError(f'no runs of worker "{there}" on {self.host.name}')
        return row

    def _add(self, there: dict, state: str) -> dict:
        """The row of a worker launched there. Its ticket and lock name files and locks here, so they are checked."""
        card = str(there["card"])
        card = card if dispatch.KEY_RE.match(card) and card[0].isalnum() else ""
        lock = there["key"] if card and str(there["key"]).endswith(f":{card}") else ""
        name = self.home_name(there["name"])
        self.store.save(name, there=there["name"], host=self.host.name, state=state, lock=lock, card=card,
                        project=there.get("listed") or there["project"], branch=there["branch"], orchestrator=there["orchestrator"],
                        launched_at=0)
        return self.store.worker(name) or {}

    def _follow(self, hub: Hub, seen: list[dict], tracked: list[str], began: float) -> None:
        """Workers seen there become sessions here; a worker that ended gives its ticket back."""
        for there in seen:
            with self._apart(str(there["name"])), self.turn:
                self._follow_one(hub, there, began)
        for there_name in set(tracked) - {there["name"] for there in seen}:
            worker = self.store.find(self.host.name, there_name)
            name = worker["name"] if worker else ""
            if worker and not self.launching[name] and self.clock() - worker["launched_at"] > LAUNCH_SECONDS:
                self._unlock(hub, worker)
                self.store.save(name, state="ended")
                self._alert(hub, worker, f"{name} did not start on {self.host.name}; the ticket is free again")

    def _follow_one(self, hub: Hub, there: dict, began: float) -> None:
        worker = self.store.find(self.host.name, there["name"])
        if worker is None:
            if not there["live"]:
                return
            worker = self._add(there, "launching")
        name = worker["name"]
        if not there["live"] and (self.launching[name] or worker["launched_at"] >= began):
            return  # looked at before it was launched or resumed
        if there["live"] and (worker["state"] != "live" or worker["run"] != there["id"]):
            self.store.save(name, state="live", run=there["id"], branch=there["branch"])
            hub.join(name, there["tool"], there["project"], f"{worker['card']} on {self.host.name}")
            self._lock(hub, self.store.worker(name) or {})
        session = json.dumps([there["state"], there["status"]])
        if session != worker["session"]:
            hub.set_status(name, there["state"] if there["state"] in STATES else "working", there["status"])
            self.store.save(name, session=session)
        if not there["live"] and worker["state"] != "ended":
            self._unlock(hub, worker)
            self.store.save(name, state="ended", run=there["id"], unlocked=0)

    # ---------- mail ----------

    def _bring(self, hub: Hub, message: dict) -> None:
        """Takes one message of a worker, or of the hub about one; a `done` waits for its branch beside the round."""
        if message["sender"] == SYSTEM:
            self._copy(hub, message, SYSTEM)
            return
        worker = self.store.find(self.host.name, message["sender"])
        if worker is None:
            return
        if message["kind"] == "done":
            self.store.add_finished(self.host.name, message)
        else:
            self._copy(hub, message, worker["name"])

    def _copy(self, hub: Hub, message: dict, sender: str, tail: str = "", ref: str | None = None) -> None:
        """Posts the copy into this hub; twice is as good as once."""
        mark = f"[{self.host.name}#{message['id']}]"
        if self.store.begin_copy(self.host.name, message["id"]) == "done":
            return
        tail = tail[:MAX_TEXT // 2]
        text = message["text"][:MAX_TEXT - len(mark) - len(tail) - 1]
        known = f"{mark} {text}".rstrip()[:KNOWN_BY]  # the number alone may be of the hub before this one
        row = hub.db.execute("SELECT id FROM messages WHERE sender = ? AND substr(text, 1, ?) = ?",
                             (sender, len(known), known)).fetchone()
        if row:
            self.store.end_copy(self.host.name, message["id"], row["id"])
            return
        to = self.store.find(self.host.name, message["recipient"])
        text += tail
        copy = hub.post(sender, f"{mark} {text}", to=to["name"] if to else message["recipient"],
                        project=message["project"], kind=message["kind"] if message["kind"] in KINDS else "update",
                        ref=message["ref"] if ref is None else ref,
                        mode="steer" if message["mode"] != "queue" else "queue", system=sender == SYSTEM)
        self.store.end_copy(self.host.name, message["id"], copy["id"])

    def _deliver(self) -> None:
        """Brings the branch of every finished worker in a thread of its own: a big one takes minutes."""
        for message in self.store.finished(self.host.name):
            if message["id"] not in self._delivering:
                self._delivering.add(message["id"])
                threading.Thread(target=self._deliver_one, args=(message,), name=f"branch-{self.host.name}",
                                 daemon=True).start()

    def _deliver_one(self, message: dict) -> None:
        try:
            worker = self.store.find(self.host.name, message["sender"]) or {}
            result = self.collect(worker["name"])
            hub = self.hub_factory()
            try:
                self._copy(hub, message, worker["name"], f"\n{describe(result, self.host.name)}", result["report"])
            finally:
                hub.close()
            self.store.drop_finished(self.host.name, message["id"])
        except Exception as exc:  # it stays among the finished ones and the next round takes it again
            print(f"{self.host.name}: done #{message['id']}: {exc}", file=sys.stderr, flush=True)
        finally:
            self._delivering.discard(message["id"])

    def _send(self, hub: Hub) -> None:
        """Takes this hub's messages for workers there; the request number keeps a repeat from posting twice."""
        names = {w["name"]: w["there"] for w in self.store.workers(self.host.name)}
        after = self.store.cursor(self.host.name, "out") or 0
        rows = hub.db.execute("SELECT * FROM messages WHERE id > ? ORDER BY id", (after,)).fetchall()
        for m in map(dict, rows):
            own = self.store.worker(m["sender"])
            if m["recipient"] in names and not (own and own["host"] == self.host.name):
                try:
                    self.remote.call("post", request=f"mail-{self.local.name}-{m['id']}-{m['at']}", sender=m["sender"],
                                     to=names[m["recipient"]], text=m["text"], kind=m["kind"], ref=m["ref"], mode=m["mode"],
                                     project=m["project"])
                except (Disconnected, TryLater):
                    raise
                except HubError as exc:  # refused there: waiting would hold up the rest
                    if m["sender"] != SYSTEM:
                        hub.post(SYSTEM, f"message #{m['id']} to {m['recipient']} was not taken on {self.host.name}: "
                                 f"{exc}", to=m["sender"], project=m["project"], kind="alert", ref=m["ref"], system=True)
            self.store.set_cursor(self.host.name, "out", m["id"])

    # ---------- the branch and the report ----------

    def collect(self, name: str) -> dict:
        """Fetches the worker's branch into refs/remotes/<machine>/ and its report; a failure is part of the result."""
        with self._collect:
            worker = self.store.worker(name)
            if worker is None:
                raise HubError(f"{name} was not launched on {self.host.name}")
            result: dict = {"ref": "", "head": "", "commits": 0, "dirty": 0, "report": "", "error": ""}
            try:
                got = self.remote.bundle(worker["there"], worker["base"] or None)
                result.update(head=got["head"], commits=got["commits"], dirty=got["dirty"])
                repo = self.local.projects.get(worker["project"])
                if repo is None:
                    raise HubError(f'project "{worker["project"]}" has no folder under hosts.{self.local.name}.projects')
                if got["report"]:
                    result["report"] = str(self._save_report(worker, repo, got["report"]))
                if got["bundle"]:
                    result["ref"] = self._fetch(repo, got["branch"], got["bundle"])
            except (HubError, OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
                result["error"] = str(exc) or type(exc).__name__
            self.store.save(name, collected=json.dumps(result, ensure_ascii=False))
            return result

    def _save_report(self, worker: dict, repo: Path, text: str) -> Path:
        root = Path(asf_config.find_project_root(str(repo)))
        orch = asf_config.orchestration_config(asf_config.load_config(str(root))) or {}
        folder = Path(orch.get("dir") or "temp/plans/orchestrate").expanduser()
        base = folder if folder.is_absolute() else root / folder
        path = base / (worker["card"] or worker["name"]) / f"report-{self.host.name}.md"
        if base.resolve() not in path.resolve().parents:
            raise HubError(f"the report of {worker['name']} would leave {base}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _fetch(self, repo: Path, branch: str, bundle: str) -> str:
        ref = f"refs/remotes/{self.host.name}/{branch}"
        self._git(repo, "check-ref-format", ref)
        if self.host.name in self._git(repo, "remote").split():
            raise HubError(f'the repository has a git remote "{self.host.name}": rename the machine in hosts.json')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "branch.bundle"
            path.write_bytes(base64.b64decode(bundle, validate=True))
            self._git(repo, "fetch", "--quiet", "--no-tags", str(path), f"+refs/heads/{branch}:{ref}")
        return ref

    def _git(self, repo: Path, *argv: str) -> str:
        code, out, err = self.runner(["git", "-C", str(repo), *argv], None, None, GIT_TIMEOUT, None)
        if code != 0:
            raise HubError(f"git {argv[0]}: {((err or '').strip().splitlines() or [f'exit code {code}'])[-1]}")
        return out

    def forget_lock(self, name: str) -> None:
        """The owner frees the ticket of a worker that may still be at work on an unreachable machine."""
        worker = self.store.worker(name)
        if worker is None:
            raise HubError(f"{name} was not launched on {self.host.name}")
        self.store.save(name, unlocked=1)
        hub = self.hub_factory()
        try:
            with suppress(HubError):
                self._unlock(hub, worker)
        finally:
            hub.close()


def describe(result: dict, host: str) -> str:
    """What came of collecting a branch, in one line."""
    if result["error"]:
        return f"The branch is still on {host}: {result['error']}. Try again with asf-console collect."
    parts = [f"Branch {result['ref'].removeprefix('refs/remotes/')} ({result['commits']} commits)"
             if result["ref"] else "No commits"]
    if result["report"]:
        parts.append(f"report {result['report']}")
    if result["dirty"]:
        parts.append(f"{result['dirty']} uncommitted files stay on {host}")
    return ", ".join(parts) + "."
