"""Keeps the home hub in step with another machine: ticket locks, sessions, mail both ways and finished branches."""
from __future__ import annotations

import base64
import binascii
import json
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import asf_config
from asf_hub import dispatch
from asf_hub.store import CLAIM_TTL, KINDS, MAX_TEXT, OWNER, STATES, SYSTEM, Hub, HubBusy, HubError

from .hosts import HostConfig
from .link import Disconnected
from .store import Store

RENEW_SECONDS = 300
LAUNCH_SECONDS = 300
GIT_TIMEOUT = 120
BUSY_PAUSE, QUIET_PAUSE = 3.0, 15.0


class Mirror:
    """One other machine. `step` is one round; `watch` repeats it in a thread."""

    def __init__(self, host: HostConfig, remote: Any, local: HostConfig, store: Store,
                 hub_factory: Callable[[], Hub] = Hub, clock: Callable[[], float] = time.time,
                 runner: dispatch.Runner = dispatch.subprocess_runner):
        self.host, self.remote, self.local, self.store = host, remote, local, store
        self.hub_factory, self.clock, self.runner = hub_factory, clock, runner
        self.launching: set[str] = set()  # launches this process is waiting for
        self.starting = threading.Lock()  # one launch or resume at a time: the loser must not free the winner's ticket
        self._step = threading.Lock()
        self._collect = threading.Lock()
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
            try:
                self.step()
                self._report("")
            except Exception as exc:  # the next round tries again; the log keeps each new reason once
                self._report(str(exc) or type(exc).__name__)
            busy = any(w["state"] != "ended" for w in self.store.workers(self.host.name))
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
            try:
                self._renew(hub)
                tracked = [w["there"] for w in self.store.workers(self.host.name) if w["state"] != "ended"]
                if self.store.cursor(self.host.name, "out") is None:
                    self.store.set_cursor(self.host.name, "out", hub.last_id())
                after = self.store.cursor(self.host.name, "in")
                got = self.remote.sync(after=after, names=tracked)
                self._follow(hub, got["workers"], tracked)
                for message in got["messages"]:
                    self._bring(hub, message)
                    self.store.set_cursor(self.host.name, "in", message["id"])
                if got["cursor"] < (after or 0):
                    self.store.forget_copies(self.host.name, got["cursor"])
                self.store.set_cursor(self.host.name, "in", got["cursor"])
                self._send(hub)
            finally:
                hub.close()

    def _renew(self, hub: Hub) -> None:
        now = self.clock()
        for worker in self.store.workers(self.host.name):
            if worker["state"] != "ended" and now - worker["renewed_at"] >= RENEW_SECONDS:
                self._lock(hub, worker)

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
        """The worker's name in this hub: a worker of this machine may have the same one."""
        return there if there.endswith(f"-{self.host.name}") else f"{there}-{self.host.name}"

    def _follow(self, hub: Hub, seen: list[dict], tracked: list[str]) -> None:
        """Workers seen there become sessions here; a worker that ended gives its ticket back."""
        for there in seen:
            name = self.home_name(there["name"])
            worker = self.store.worker(name)
            if worker is None:
                if not there["live"]:
                    continue
                self.store.save(name, there=there["name"], host=self.host.name, state="launching", lock=there["key"], project=there["project"],
                                branch=there["branch"], orchestrator=there["orchestrator"], card=there["card"],
                                launched_at=self.clock())
                worker = self.store.worker(name) or {}
            session = json.dumps([there["state"], there["status"]], ensure_ascii=False)
            if there["live"] and (worker["state"] != "live" or worker["run"] != there["id"]):
                self.store.save(name, state="live", run=there["id"], branch=there["branch"], unlocked=0)
                hub.join(name, there["tool"], there["project"], f"{there['card']} on {self.host.name}")
                self._lock(hub, self.store.worker(name) or {})
            if session != worker["session"]:
                state = there["state"] if there["state"] in STATES else "working"
                hub.set_status(name, state, there["status"])
                self.store.save(name, session=session)
            if not there["live"] and worker["state"] != "ended" and name not in self.launching:
                self._unlock(hub, worker)
                self.store.save(name, state="ended", run=there["id"])
        for name in {self.home_name(n) for n in set(tracked) - {there["name"] for there in seen}} - self.launching:
            worker = self.store.worker(name)
            if worker and self.clock() - worker["launched_at"] > LAUNCH_SECONDS:
                self._unlock(hub, worker)
                self.store.save(name, state="ended")
                self._alert(hub, worker, f"{name} did not start on {self.host.name}; the ticket is free again")

    # ---------- mail ----------

    def _bring(self, hub: Hub, message: dict) -> None:
        """Copies one message of a worker, or of the hub about one, into this hub; twice is as good as once."""
        sender = message["sender"] if message["sender"] == SYSTEM else self.home_name(message["sender"])
        mark = f"[{self.host.name}#{message['id']}]"
        worker = self.store.worker(sender) if sender != SYSTEM else None
        if sender != SYSTEM and (worker is None or worker["host"] != self.host.name):
            return
        begun = self.store.begin_copy(self.host.name, message["id"])
        if begun == "done":
            return
        if begun == "begun":
            row = hub.db.execute("SELECT id FROM messages WHERE sender = ? AND substr(text, 1, ?) = ?",
                                 (sender, len(mark), mark)).fetchone()
            if row:
                self.store.end_copy(self.host.name, message["id"], row["id"])
                return
        text, ref = message["text"], message["ref"]
        if message["kind"] == "done" and worker:
            result = self.collect(sender)
            tail = f"\n{describe(result, self.host.name)}"
            text, ref = text[:MAX_TEXT - len(mark) - len(tail) - 1] + tail, result.get("report") or ""
        to = message["recipient"]
        if self.store.worker(self.home_name(to)):
            to = self.home_name(to)
        copy = hub.post(sender, f"{mark} {text}", to=to, project=message["project"],
                        kind=message["kind"] if message["kind"] in KINDS else "update", ref=ref,
                        mode="steer" if message["mode"] != "queue" else "queue", system=sender == SYSTEM)
        self.store.end_copy(self.host.name, message["id"], copy["id"])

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
                except Disconnected:
                    raise
                except HubError as exc:  # refused there: waiting would hold up the rest
                    self._report(f"message #{m['id']} was not taken: {exc}")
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
            except (HubError, OSError, KeyError, TypeError, binascii.Error) as exc:
                result["error"] = str(exc) or type(exc).__name__
            self.store.save(name, collected=json.dumps(result, ensure_ascii=False))
            return result

    def _save_report(self, worker: dict, repo: Path, text: str) -> Path:
        root = Path(asf_config.find_project_root(str(repo)))
        orch = asf_config.orchestration_config(asf_config.load_config(str(root))) or {}
        folder = Path(orch.get("dir") or "temp/plans/orchestrate").expanduser()
        path = (folder if folder.is_absolute() else root / folder) / worker["card"] / f"report-{self.host.name}.md"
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
