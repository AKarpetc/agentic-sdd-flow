"""This machine: its workers from the session hub and the owner's actions on them."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path

import asf_config
from asf_hub import dispatch, events, permits, resources
from asf_hub.store import OWNER, Hub, HubError

from . import transcript
from .hosts import HostConfig

RECENT = timedelta(hours=24)
MAX_RUNS = 2000
PAGE_EVENTS = 200
LOG_TAIL = 65536
LIVE = ("waiting", "starting", "working")


class LocalHost:
    """State and actions of the machine the console runs on; every call opens the hub for itself."""

    def __init__(self, config: HostConfig, hub_factory: Callable[[], Hub] = Hub,
                 runner: dispatch.Runner = dispatch.subprocess_runner,
                 spawner: dispatch.Spawner = dispatch.detached_spawner,
                 probe: Callable[[], resources.Snapshot] = resources.probe):
        self.config = config
        self.hub_factory = hub_factory
        self.runner, self.spawner, self.probe = runner, spawner, probe

    @contextmanager
    def _hub(self) -> Iterator[Hub]:
        hub = self.hub_factory()
        try:
            yield hub
        finally:
            hub.close()

    @contextmanager
    def _as_owner(self) -> Iterator[Hub]:
        with self._hub() as hub:
            hub.join(OWNER, "human")
            yield hub

    # ---------- state ----------

    def state(self, all_finished: bool = False) -> dict:
        """The machine line, its workers — waiting, live, then finished in the last day — and how many are hidden."""
        with self._hub() as h:
            latest: dict[str, dict] = {}
            for run in dispatch.runs(h, limit=MAX_RUNS):
                latest.setdefault(run["name"], run)
            asked: dict[str, list[dict]] = {}
            for p in permits.pending(h):
                asked.setdefault(p["worker"], []).append({k: p[k] for k in ("id", "title", "reason")})
            since = (h.clock() - RECENT).isoformat()
            shown, hidden = [], 0
            for run in latest.values():
                live = run["state"] in dispatch.ALIVE_STATES
                if live or all_finished or (run["ended_at"] or run["started_at"]) >= since:
                    shown.append(self._worker(h, run, asked.get(run["name"], []) if live else []))
                else:
                    hidden += 1
            shown.sort(key=lambda w: w["ended_at"] or w["started_at"], reverse=True)
            shown.sort(key=lambda w: LIVE.index(w["state"]) if w["state"] == "waiting" else
                       1 if w["state"] in LIVE else 2)
            return {"host": self._line(h), "workers": shown, "hidden": hidden}

    def _line(self, h: Hub) -> dict:
        """What the machine still takes, by the limits of its first project."""
        orch = next((o for o in map(self._orchestration, self.config.projects) if o), None)
        room = dispatch.room(h, resources.settings(orch), probe=self.probe)
        snap = room.snapshot
        used = round(100 * (1 - snap.available / snap.total)) if snap.total and snap.available is not None else None
        return {"name": self.config.name, "live": room.live, "slots": room.slots, "memory": used,
                "projects": sorted(self.config.projects), "tools": list(self.config.tools)}

    def _worker(self, h: Hub, run: dict, asked: list[dict]) -> dict:
        session = h.session(run["name"]) or {}
        question = self._open_question(h, run, session)
        state = self._state(h, run, session, bool(question or asked))
        action = events.last_action(events.read(run["log"], tail_bytes=LOG_TAIL)) if state in LIVE else None
        return {"host": self.config.name, "name": run["name"], "run": run["id"], "tool": run["tool"],
                "card": run["card"], "project": run["project"], "branch": run["branch"],
                "orchestrator": run["orchestrator"], "state": state,
                "text": question or session.get("status") or "", "permits": asked,
                "action": {"kind": action["kind"], "text": action["text"]} if action else None,
                "report": run["report"] if run["report"] and Path(run["report"]).is_file() else "",
                "started_at": run["started_at"], "ended_at": run["ended_at"]}

    @staticmethod
    def _open_question(h: Hub, run: dict, session: dict) -> str:
        """The worker's last question, unless it was answered, came before this run or the worker went on."""
        q = h.db.execute("SELECT * FROM messages WHERE sender = ? AND kind = 'question' AND ref NOT LIKE 'perm:%' "
                         "ORDER BY id DESC LIMIT 1", (run["name"],)).fetchone()
        if not q or q["at"] < run["started_at"]:
            return ""
        if session.get("state") in ("working", "done") and (session.get("status_at") or "") > q["at"]:
            return ""
        answered = h.db.execute("SELECT 1 FROM messages WHERE recipient = ? AND id > ? AND kind != 'event' LIMIT 1",
                                (run["name"], q["id"])).fetchone()
        return "" if answered else q["text"]

    @staticmethod
    def _state(h: Hub, run: dict, session: dict, asks: bool) -> str:
        """`waiting` while the worker needs an answer it has not got; an ended run is done, failed, stopped or lost."""
        if run["state"] in dispatch.ALIVE_STATES:
            stuck = session.get("state") in ("waiting", "blocked") and not h.db.execute(
                "SELECT 1 FROM messages WHERE recipient = ? AND at > ? AND kind != 'event' LIMIT 1",
                (run["name"], session.get("status_at") or "")).fetchone()
            if asks or stuck:
                return "waiting"
            return "starting" if run["state"] == "starting" else "working"
        if run["state"] != "exited":
            return run["state"]
        done = session.get("state") == "done" or h.db.execute(
            "SELECT 1 FROM messages WHERE sender = ? AND kind = 'done' AND at >= ? LIMIT 1",
            (run["name"], run["started_at"])).fetchone()
        return "done" if done else "failed"

    def transcript(self, worker: str, start: int | None = None, version: str | None = None) -> dict:
        """The worker's events from `start` (default: the last ones), or `unchanged` for the version already shown."""
        with self._hub() as h:
            name = dispatch.last_run(h, worker)["name"]
            runs = [dict(r) for r in h.db.execute("SELECT * FROM runs WHERE name = ?", (name,))]
            messages = [dict(r) for r in h.db.execute(
                "SELECT * FROM messages WHERE sender = ? OR recipient = ? ORDER BY id", (name, name))]
        found = transcript.collect(runs, messages)
        total = len(found)
        start = max(0, total - PAGE_EVENTS) if start is None else min(max(0, start), total)
        now = hashlib.sha1(json.dumps([total, start, found[-3:]]).encode()).hexdigest()[:16]
        if version == now:
            return {"unchanged": True}
        return {"version": now, "total": total, "start": start, "events": found[start:]}

    # ---------- actions of the owner ----------

    def tell(self, worker: str, text: str, now: bool = False) -> dict:
        """A message to a running worker; a finished one resumes, and its orchestrator hears of it."""
        with self._as_owner() as h:
            out = dispatch.tell(h, worker, OWNER, text, spawner=self.spawner, now=now, probe=self.probe)
            if out["how"] == "resume" and out["run"]["orchestrator"] != OWNER:
                run = out["run"]
                h.post(OWNER, f"resumed {run['name']}: {text}", to=run["orchestrator"], project=run["project"],
                       kind="event", ref=run["card"])
            return out

    def stop(self, worker: str) -> dict:
        with self._as_owner() as h:
            return dispatch.stop(h, worker, OWNER)

    def permit(self, perm_id: int, allow: bool) -> dict:
        with self._as_owner() as h:
            return permits.decide(h, perm_id, allow, OWNER)

    def dispatch(self, project: str, key: str, brief: str, tool: str, model: str | None = None) -> dict:
        """Launches a worker of the owner's on a new brief; a refused launch leaves no brief behind."""
        repo = self.config.projects.get(project)
        if repo is None:
            raise HubError(f'project "{project}" is not in hosts.json: add its folder under '
                           f"hosts.{self.config.name}.projects")
        if tool not in self.config.tools:
            raise HubError(f'tool "{tool}": {self.config.name} has {", ".join(self.config.tools)}')
        key = key.strip()
        if not dispatch.KEY_RE.match(key) or not key[0].isalnum():
            raise HubError(f'task key "{key}": letters, digits and ".-_", up to 40 characters — e.g. ABC-123')
        if not brief.strip():
            raise HubError("the brief is empty: say what the worker does")
        root, orch = self._root(project), self._orchestration(project)
        if orch is None:
            raise HubError(f"{root}: {dispatch.NO_CONFIG}")
        folder = Path(orch["dir"]).expanduser()
        path = self._write_brief((folder if folder.is_absolute() else root / folder) / key, brief)
        try:
            with self._as_owner() as h:
                plan = dispatch.plan(OWNER, tool, repo, key, path, orch, root, model=model or None)
                return dispatch.dispatch(h, plan, runner=self.runner, spawner=self.spawner, probe=self.probe)
        except BaseException:
            path.unlink()
            with suppress(OSError):  # an earlier brief or report lives there
                path.parent.rmdir()
            raise

    @staticmethod
    def _write_brief(folder: Path, text: str) -> Path:
        """The brief under the first free name: brief.md, brief-2.md, …"""
        folder.mkdir(parents=True, exist_ok=True)
        number = 1
        while True:
            path = folder / ("brief.md" if number == 1 else f"brief-{number}.md")
            try:
                with open(path, "x", encoding="utf-8") as out:
                    out.write(text)
                return path
            except FileExistsError:
                number += 1

    def _root(self, project: str) -> Path:
        return Path(asf_config.find_project_root(str(self.config.projects[project])))

    def _orchestration(self, project: str) -> dict | None:
        return asf_config.orchestration_config(asf_config.load_config(str(self._root(project))))
