"""All the machines together: finds a worker's machine, picks one for a launch and keeps the tickets apart."""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from asf_hub import dispatch, redact
from asf_hub.store import CLAIM_TTL, OWNER, Hub, HubError, check_name

from .hosts import Config
from .link import Disconnected
from .local import LocalHost
from .mirror import Mirror
from .poller import Poller
from .remote import RemoteHost
from .store import Store

AUTO = "auto"
GIT_TIMEOUT = 60


class NoMachine(HubError):
    """hosts.json has no machine of this name."""


def far_brief(brief: str, machine: str, repo: str) -> str:
    """The brief with what a worker on another computer has to know."""
    return f"""{brief.rstrip()}

## You work on another computer

You run on the computer "{machine}", not on the one this brief was written on. Paths of that computer do not exist
here. The project's clone is {repo}. Take `.env` and other local files from the clone and install the dependencies
yourself. Commit everything that has to come back: only commits and the report are taken from here.
"""


class Fleet:
    """`pollers` answer the page, `mirrors` keep the hubs in step; both are empty of other machines when there are none."""

    def __init__(self, home: str, pollers: dict[str, Poller], mirrors: dict[str, Mirror] | None = None,
                 store: Store | None = None, hub_factory: Callable[[], Hub] = Hub,
                 clock: Callable[[], float] = time.time,
                 machines_of: Callable[[str], tuple[str, ...]] | None = None):
        self.machines_of = machines_of or (lambda project: tuple(pollers))
        self.home, self.pollers, self.mirrors = home, pollers, mirrors or {}
        self.store, self.hub_factory, self.clock = store, hub_factory, clock

    def start(self) -> None:
        for mirror in self.mirrors.values():
            mirror.watch()

    def close(self) -> None:
        for mirror in self.mirrors.values():
            mirror.close()
            mirror.remote.close()
        for poller in self.pollers.values():
            poller.close()

    # ---------- the page's view ----------

    def state(self, all_finished: bool = False) -> dict:
        states = [poller.state(all_finished=all_finished) for poller in self.pollers.values()]
        workers = [self._with_branch(worker) for state in states for worker in state["workers"]]
        machines = [state["host"] for state in states]
        for line in machines:
            line["projects"] = [p for p in line.get("projects", []) if line["name"] in self.machines_of(p)]
        return {"hosts": machines, "workers": workers,
                "hidden": sum(state["hidden"] for state in states)}

    def _with_branch(self, worker: dict) -> dict:
        """A worker of another machine with its name in this hub, what was collected from it and whether it holds its
        ticket here."""
        mirror = self.mirrors.get(worker.get("host", ""))
        if mirror is None or self.store is None:
            return worker
        row = self.store.find(mirror.host.name, worker["name"])
        if row is None:
            return {**worker, "home_name": mirror.home_name(worker["name"]), "collected": None, "locked": ""}
        return {**worker, "home_name": row["name"], "collected": json.loads(row["collected"]) if row["collected"] else None,
                "locked": row["lock"] if row["state"] != "ended" and not row["unlocked"] else ""}

    def machine(self, name: object) -> Poller:
        poller = self.pollers.get(name) if isinstance(name, str) else None
        if poller is None:
            raise NoMachine(f"no machine {name}")
        return poller

    def transcript(self, host: str, worker: str, start: int | None = None, version: str | None = None) -> dict:
        return self.machine(host).host.transcript(worker=worker, start=start, version=version)

    def notes(self) -> dict:
        """The notes of every connected machine, the latest first, and why a machine's are missing. The machines are
        asked at once: one that is slow holds up the answer only once."""
        def ask(name: str) -> tuple[list[dict], str]:
            if not getattr(self.pollers[name].host, "connected", True):
                return [], f"{name}: not connected"  # connecting takes longer than the page waits
            try:
                return self.pollers[name].host.notes()["notes"], ""
            except Exception as exc:  # whatever breaks one machine must not hide the notes of the others
                return [], f"{name}: {redact.scrub(str(exc)) or type(exc).__name__}"
        with ThreadPoolExecutor(max_workers=max(1, len(self.pollers))) as pool:
            answers = list(pool.map(ask, list(self.pollers)))
        found = sorted((note for rows, _ in answers for note in rows), key=lambda n: n["updated_at"], reverse=True)
        return {"notes": found, "missing": [why for _, why in answers if why]}

    # ---------- actions ----------

    def _find(self, host: str | None, worker: str) -> tuple[str, str]:
        """The worker's machine and its name there; without `host` the name in this hub tells."""
        if host is not None:
            self.machine(host)
            return host, worker
        row = self.store.worker(worker) if self.store else None
        if row:
            return row["host"], row["there"]
        for name, mirror in self.mirrors.items():  # launched there by hand and not followed yet
            for seen in self.pollers[name].state(all_finished=True)["workers"]:
                if mirror.home_name(seen["name"]) == worker:
                    return name, seen["name"]
        there, _, name = worker.rpartition(".")
        return (name, there) if there and name in self.mirrors else (self.home, worker)

    def tell(self, host: str | None, worker: str, text: str, now: bool = False, by: str = OWNER) -> dict:
        host, worker = self._find(host, worker)
        mirror = self.mirrors.get(host)
        if mirror is None:
            return self.machine(host).host.tell(worker, text, now=now, by=by)
        row = self._store.find(host, worker) or mirror.adopt(worker)
        out = None if row["state"] == "ended" else self._tell_far(mirror, row["name"], text, now, by, alone=False)
        if out is None:
            with mirror.starting:
                out = self._tell_far(mirror, row["name"], text, now, by, alone=True)
        assert out is not None
        return out

    def _tell_far(self, mirror: Mirror, name: str, text: str, now: bool, by: str, alone: bool) -> dict | None:
        """A finished worker takes its ticket again before it goes on; a ticket taken meanwhile refuses. One thought
        live may have ended unseen: then it goes on all the same, and the mirror sees to the ticket. None when the
        worker has ended and the caller does not hold `mirror.starting` (`alone`)."""
        with mirror.turn:
            row = self._store.worker(name) or {}
            ended = row["state"] == "ended"  # another message may have resumed it since
            if ended and not alone:
                return None
            if ended:
                self._claim(name, row["lock"], mirror)
                self._store.save(name, state="launching", renewed_at=self.clock(), unlocked=0)
            mirror.launching[name] += 1
        try:
            out = mirror.remote.tell(worker=row["there"], text=text, now=now, by=by)
            if out["how"] == "resume" and not ended:
                self._store.save(name, state="launching", renewed_at=0, unlocked=0)
        except HubError as exc:
            if ended and not (isinstance(exc, Disconnected) and exc.sent):
                self._release(name, row["lock"])
                self._store.save(name, state="ended")
            raise
        finally:
            self._begun(mirror, name)
        if out["how"] == "resume" and row["orchestrator"] not in ("", by):
            self._post(by, f"resumed {name}: {text}", row)
        return out

    def _begun(self, mirror: Mirror, name: str) -> None:
        """The launch or message is over: looks that began before this moment say nothing about the worker."""
        with mirror.turn:
            self._store.save(name, launched_at=self.clock())
            mirror.launching[name] -= 1
        mirror.wake()

    def stop(self, host: str | None, worker: str, by: str = OWNER) -> dict:
        host, worker = self._find(host, worker)
        mirror = self.mirrors.get(host)
        if mirror is None:
            return self.machine(host).host.stop(worker, by=by)
        try:
            return mirror.remote.stop(worker=worker, by=by)
        finally:
            mirror.wake()

    def permit(self, host: str, perm_id: int, allow: bool) -> dict:
        return self.machine(host).host.permit(perm_id, allow)

    def collect(self, host: str | None, worker: str) -> dict:
        host, worker = self._find(host, worker)
        mirror = self._mirror(host, "its branch is already here")
        return mirror.collect((self._store.find(host, worker) or mirror.adopt(worker))["name"])

    def unlock(self, host: str | None, worker: str) -> dict:
        host, worker = self._find(host, worker)
        mirror = self._mirror(host, "free its ticket with asf-hub release")
        if mirror.remote.connected:
            raise HubError(f"{host} answers: stop the worker instead, its ticket is free when it ends")
        mirror.forget_lock(self._row(host, worker)["name"])
        return {"name": worker}

    def _row(self, host: str, there: str) -> dict:
        row = self._store.find(host, there)
        if row is None:
            raise HubError(f"{there} is not known on {host} yet")
        return row

    def _mirror(self, host: str, hint: str) -> Mirror:
        mirror = self.mirrors.get(host)
        if mirror is None:
            raise HubError(f"the worker is on this machine: {hint}")
        return mirror

    def dispatch(self, host: str, project: str, key: str, brief: str, tool: str, model: str | None = None,
                 by: str = OWNER, base: str | None = None, reuse: bool = False) -> dict:
        """Launches a worker on `host`, or with `auto` where most workers still fit, this machine last."""
        allowed = self.machines_of(project)
        if allowed and host != AUTO and host in self.pollers and host not in allowed:
            raise HubError(f"{project} may run only on {', '.join(allowed)}: change it with asf-console projects place "
                           f"{project} {' '.join(allowed)} {host}")
        commit = self._commit(project, base) if self.mirrors else None
        if host == AUTO:
            host = self._pick(project, tool, commit)
        mirror = self.mirrors.get(host)
        if mirror is None:
            local = self.machine(host).host
            return {"host": host, **local.dispatch(project, key, brief, tool, model=model, by=by, base=base or "HEAD")}
        there = mirror.remote.check(project=project, tool=tool, commit=commit)
        if there["problem"]:
            raise HubError(f"{host}: {there['problem']}")
        repo = Path(there.get("repo") or mirror.host.projects[project])
        with mirror.starting:
            return {"host": host, **self._dispatch_far(mirror, project, repo, key, brief, tool, model, by, commit, base,
                                                       reuse)}

    def _commit(self, project: str, base: str | None) -> str | None:
        """The commit a worker elsewhere starts from, by the clone of this machine; None without a clone."""
        local = next(iter(self.mirrors.values())).local
        repo = local.projects.get(project)
        if repo is None:
            return None
        code, out, _ = dispatch.subprocess_runner(["git", "-C", str(repo), "rev-parse", "--verify", "--end-of-options",
                                                   f"{base or 'HEAD'}^{{commit}}"], None, None, GIT_TIMEOUT)
        if code != 0:
            raise HubError(f'{repo} has no commit "{base or "HEAD"}"')
        return out.strip()

    def _pick(self, project: str, tool: str, commit: str | None) -> str:
        def ask(name: str) -> dict:
            try:
                return self.machine(name).host.check(project=project, tool=tool,
                                                     commit=commit if name in self.mirrors else None)
            except HubError as exc:
                return {"slots": 0, "problem": str(exc)}

        allowed = self.machines_of(project)
        names = [name for name in self.pollers if not allowed or name in allowed]
        with ThreadPoolExecutor(max(1, len(names))) as pool:
            found = dict(zip(names, pool.map(ask, names)))
        fit = [name for name in names if not found[name]["problem"]]
        if not fit:
            raise HubError("no machine takes it: " + "; ".join(f"{name}: {found[name]['problem']}" for name in names))
        return max(fit, key=lambda name: (name != self.home, found[name]["slots"], -names.index(name)))

    def _dispatch_far(self, mirror: Mirror, project: str, repo: Path, key: str, brief: str, tool: str,
                      model: str | None, by: str, commit: str | None, base: str | None, reuse: bool) -> dict:
        """The ticket's lock is taken in this hub first and given back when the launch is refused; when nobody knows
        whether it happened, the mirror finds out. `base` counts where this machine has no clone to name the commit."""
        key = key.strip()
        name = check_name(f"{repo.name}-{key.lower()}-{tool}-{mirror.host.name}")
        known = self._store.worker(name)
        if known is not None and known["state"] != "ended":
            raise HubError(f"{name} is already running on {mirror.host.name}: message it with tell or stop it first")
        mirror.step()  # the messages of the launch must come after the first number that is carried
        lock = self.machine(self.home).host.lock(project, key)
        self._claim(name, lock, mirror, tool, repo.name, key)
        mirror.launching[name] += 1
        try:
            self._store.save(name, there=name, host=mirror.host.name, lock=lock, project=project, base=commit or "",
                             orchestrator=by, card=key, state="launching", launched_at=self.clock(),
                             renewed_at=self.clock(), unlocked=0, conflict="", collected="")
            try:
                mirror.remote.dispatch(project=project, key=key, brief=far_brief(brief, mirror.host.name, str(repo)),
                                       tool=tool, model=model, by=by, name=name, base=commit or base or "HEAD",
                                       reuse=reuse)
            except HubError as exc:
                if not (isinstance(exc, Disconnected) and exc.sent):
                    self._release(name, lock)
                    self._store.save(name, state="ended")
                raise
        finally:
            self._begun(mirror, name)
        self._post(by, f"launched {name} ({tool}) on {mirror.host.name}: {key}", {"project": repo.name, "card": key})
        return {"name": name}

    @property
    def _store(self) -> Store:
        assert self.store is not None
        return self.store

    def _claim(self, name: str, lock: str, mirror: Mirror, tool: str = "", project: str = "", key: str = "") -> None:
        hub = self.hub_factory()
        try:
            if lock:
                hub.claim(name, lock, CLAIM_TTL, f"worker on {mirror.host.name}")
            if tool:
                hub.join(name, tool, project, f"{key} on {mirror.host.name}")
            hub.set_status(name, "idle", f"starting on {mirror.host.name}")
        finally:
            hub.close()

    def _release(self, name: str, lock: str) -> None:
        hub = self.hub_factory()
        try:
            if any(held["key"] == lock and held["owner"] == name for held in hub.locks()):
                hub.release(name, lock)
        finally:
            hub.close()

    def _post(self, by: str, text: str, row: dict) -> None:
        hub = self.hub_factory()
        try:
            if by == OWNER:
                hub.join(OWNER, "human")
            hub.post(by, text, to=row.get("orchestrator"), project=row["project"], kind="event", ref=row["card"])
        finally:
            hub.close()


def build(config: Config, store: Store, hub_factory: Callable[[], Hub] = Hub) -> Fleet:
    """The fleet of `hosts.json`: this machine over its hub, the others over ssh."""
    local = config.local
    pollers = {local.name: Poller(local.name, LocalHost(local, hub_factory=hub_factory))}
    mirrors = {}
    for host in config.others:
        remote: Any = RemoteHost(host)
        pollers[host.name] = Poller(host.name, remote, store=store)
        mirrors[host.name] = Mirror(host, remote, local, store, hub_factory=hub_factory)
    return Fleet(local.name, pollers, mirrors, store, hub_factory, machines_of=config.machines_of)
