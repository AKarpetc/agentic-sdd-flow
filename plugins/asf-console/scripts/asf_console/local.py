"""The machine this code runs on: its workers from the session hub and the actions on them."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asf_config
from asf_hub import dispatch, events, notes, permits, redact, resources
from asf_hub.store import MAX_TEXT, OWNER, SYSTEM, Hub, HubError

from . import clones, transcript
from .hosts import HostConfig

RECENT = timedelta(hours=24)
MAX_RUNS = 2000
PAGE_EVENTS = 200
MAX_NOTES = 200
LOOK_AGAIN = 60.0  # seconds between two searches for a clone that is not there yet
LOG_TAIL = 65536
LIVE = ("waiting", "starting", "working")
GIT_TIMEOUT = 120
CLONE_SECONDS = 160.0
SYNC_MESSAGES = 200
MAX_BUNDLE = 200 * 1024 * 1024
MAX_REPORT = 200_000
START_WAIT = 5.0
CARRIED_RE = re.compile(r"\[[a-z0-9][a-z0-9-]{0,15}#\d+\] ")


class _Said:
    """The last question and the time of the last `done` of every session, read once: messages have no index by sender."""

    def __init__(self, h: Hub):
        self.questions = {row["sender"]: dict(row) for row in h.db.execute(
            "SELECT * FROM messages WHERE id IN (SELECT MAX(id) FROM messages WHERE kind = 'question' "
            "AND ref NOT LIKE 'perm:%' GROUP BY sender)")}
        self.done = dict(h.db.execute("SELECT sender, MAX(at) FROM messages WHERE kind = 'done' GROUP BY sender").fetchall())


class LocalHost:
    """State and actions of the machine the console runs on; every call opens the hub for itself."""

    def __init__(self, config: HostConfig, hub_factory: Callable[[], Hub] = Hub,
                 runner: dispatch.Runner = dispatch.subprocess_runner,
                 spawner: dispatch.Spawner = dispatch.detached_spawner,
                 probe: Callable[[], resources.Snapshot] = resources.probe):
        self.config = config
        self.hub_factory = hub_factory
        self.runner, self.spawner, self.probe = runner, spawner, probe
        self.several: dict[str, list[Path]] = {}
        self._look_for_clones()

    def _look_for_clones(self) -> None:
        self._looked = time.monotonic()
        missing = {p: key for p, key in self.config.wanted.items() if p not in self.config.projects}
        found = clones.by_origin(self.config.roots, missing)
        self.config.projects.update({project: repos[0] for project, repos in found.items() if len(repos) == 1})
        self.several = {project: repos for project, repos in found.items() if len(repos) > 1}

    @contextmanager
    def _hub(self) -> Iterator[Hub]:
        hub = self.hub_factory()
        try:
            yield hub
        finally:
            hub.close()

    @contextmanager
    def _acting(self, by: str) -> Iterator[Hub]:
        with self._hub() as hub:
            if by == OWNER:
                hub.join(OWNER, "human")
            yield hub

    def _git(self, folder: Path, *argv: str) -> str:
        """The output of a git command; its last line of complaint becomes the error."""
        code, out, err = self.runner(["git", "-C", str(folder), *argv], None, None, GIT_TIMEOUT, None)
        if code != 0:
            raise HubError(f"git {argv[0]}: {((err or '').strip().splitlines() or [f'exit code {code}'])[-1]}")
        return out.strip()

    # ---------- state ----------

    def state(self, all_finished: bool = False) -> dict:
        """The machine line, its workers — waiting, live, then finished in the last day — and how many are hidden."""
        with self._hub() as h:
            latest: dict[str, dict] = {}
            for run in dispatch.runs(h, limit=MAX_RUNS):
                latest.setdefault(run["name"], run)
            asked: dict[str, list[dict]] = {}
            for p in permits.pending(h):
                asked.setdefault(p["worker"], []).append(
                    {"id": p["id"], "title": redact.scrub(p["title"]), "reason": redact.scrub(p["reason"])})
            since = (h.clock() - RECENT).isoformat()
            said = _Said(h)
            shown, hidden = [], 0
            for run in latest.values():
                live = run["state"] in dispatch.ALIVE_STATES
                session = h.session(run["name"]) or {}
                last = run["ended_at"] or max(run["started_at"], session.get("status_at") or "")
                old = not live and last < since
                if old and not all_finished:
                    hidden += 1
                    continue
                worker = self._worker(h, run, session, said, asked.get(run["name"], []) if live else [])
                shown.append({**worker, "old": old})
            shown.sort(key=lambda w: w["ended_at"] or w["started_at"], reverse=True)
            shown.sort(key=lambda w: LIVE.index(w["state"]) if w["state"] == "waiting" else
                       1 if w["state"] in LIVE else 2)
            return {"host": self._line(h), "workers": shown, "hidden": hidden}

    def _line(self, h: Hub) -> dict:
        """What the machine still takes, by the limits of its first project."""
        if set(self.config.wanted) - set(self.config.projects) and time.monotonic() - self._looked > LOOK_AGAIN:
            self._look_for_clones()
        projects = list(self.config.projects)  # another request may add a clone meanwhile
        orch = next((o for o in map(self._orchestration, projects) if o), None)
        room = dispatch.room(h, resources.settings(orch), probe=self.probe)
        snap = room.snapshot
        used = round(100 * (1 - snap.available / snap.total)) if snap.total and snap.available is not None else None
        return {"name": self.config.name, "live": room.live, "slots": room.slots, "memory": used,
                "projects": sorted(projects), "tools": list(self.config.tools)}

    def _worker(self, h: Hub, run: dict, session: dict, said: _Said, asked: list[dict]) -> dict:
        question = self._open_question(h, run, session, said)
        state = self._state(h, run, session, said, bool(question or asked))
        action = events.last_action(events.read(run["log"], tail_bytes=LOG_TAIL)) if state in LIVE else None
        return {"host": self.config.name, "name": run["name"], "run": run["id"], "tool": run["tool"],
                "card": run["card"], "project": run["project"], "branch": run["branch"],
                "orchestrator": run["orchestrator"], "state": state,
                "text": redact.scrub(question or session.get("status") or ""), "permits": asked,
                "action": {"kind": action["kind"], "text": action["text"]} if action else None,
                "report": run["report"] if run["report"] and Path(run["report"]).is_file() else "",
                "started_at": run["started_at"], "ended_at": run["ended_at"]}

    @staticmethod
    def _open_question(h: Hub, run: dict, session: dict, said: _Said) -> str:
        """The worker's last question, unless it was answered, came before this run or the worker went on."""
        q = said.questions.get(run["name"])
        if not q or q["at"] < run["started_at"]:
            return ""
        if session.get("state") in ("working", "done") and (session.get("status_at") or "") > q["at"]:
            return ""
        answered = h.db.execute("SELECT 1 FROM messages WHERE recipient = ? AND id > ? AND kind != 'event' LIMIT 1",
                                (run["name"], q["id"])).fetchone()
        return "" if answered else q["text"]

    @staticmethod
    def _state(h: Hub, run: dict, session: dict, said: _Said, asks: bool) -> str:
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
        done = session.get("state") == "done" or said.done.get(run["name"], "") >= run["started_at"]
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

    def notes(self) -> dict:
        """The notes sessions left in this machine's hub, the latest first."""
        with self._hub() as h:
            return {"notes": [{**{key: n[key] for key in ("id", "project", "ref", "updated_by", "updated_at")},
                               "host": self.config.name, "title": redact.scrub(n["title"]),
                               "text": redact.scrub(n["text"]), "links": [redact.scrub(x) for x in n["links"]]}
                              for n in notes.find(h, limit=MAX_NOTES)]}

    # ---------- actions of the owner or an orchestrator ----------

    def tell(self, worker: str, text: str, now: bool = False, by: str = OWNER) -> dict:
        """A message to a running worker; a finished one resumes, and its orchestrator hears of it."""
        with self._acting(by) as h:
            out = dispatch.tell(h, worker, by, text, spawner=self.spawner, now=now, probe=self.probe)
            if out["how"] == "resume" and out["run"]["orchestrator"] != by:
                run = out["run"]
                h.post(by, f"resumed {run['name']}: {text}", to=run["orchestrator"], project=run["project"],
                       kind="event", ref=run["card"])
            return {"how": out["how"], "name": worker}

    def stop(self, worker: str, by: str = OWNER) -> dict:
        with self._acting(by) as h:
            run = dispatch.stop(h, worker, by)
            return {"name": run["name"], "state": run["state"]}

    def permit(self, perm_id: int, allow: bool) -> dict:
        with self._acting(OWNER) as h:
            perm = permits.decide(h, perm_id, allow, OWNER)
            return {"id": perm["id"], "state": perm["state"]}

    def _project(self, project: str, tool: str | None, look: bool = True) -> tuple[Path, dict]:
        """The project's repository and its orchestration config, when this machine can run `tool` there; without
        `tool` only the project itself is looked at."""
        if look and project in self.config.wanted and project not in self.config.projects:
            self._look_for_clones()
        repo = self.config.projects.get(project)
        if repo is None and project in self.several:
            raise HubError(f"{len(self.several[project])} clones of {project} on {self.config.name}: "
                           f"{', '.join(map(str, self.several[project]))}; name the right one in "
                           f"hosts.{self.config.name}.projects")
        if repo is None and project in self.config.wanted:
            raise HubError(f"no clone of {project} on {self.config.name}: asf-console projects clone {project} "
                           f"--host {self.config.name}")
        if repo is None:
            raise HubError(f'project "{project}" is not in hosts.json: add its folder under '
                           f"hosts.{self.config.name}.projects")
        if tool is not None and tool not in self.config.tools:
            raise HubError(f'tool "{tool}": {self.config.name} has {", ".join(self.config.tools)}')
        if not (repo / ".git").exists():
            raise HubError(f"{self.config.name}: {repo} is not a git repository")
        orch = self._orchestration(project)
        if orch is None:
            raise HubError(f"{self._root(project)}: {dispatch.NO_CONFIG}")
        return repo, orch

    def dispatch(self, project: str, key: str, brief: str, tool: str, model: str | None = None, by: str = OWNER,
                 name: str | None = None, base: str = "HEAD", reuse: bool = True) -> dict:
        """Launches a worker on a new brief; the brief goes again when no run came of it. Without `reuse` a branch or
        folder of the ticket that is already there refuses the launch."""
        repo, orch = self._project(project, tool)
        key = key.strip()
        if not dispatch.KEY_RE.match(key) or not key[0].isalnum():
            raise HubError(f'task key "{key}": letters, digits and ".-_", up to 40 characters — e.g. ABC-123')
        if not brief.strip():
            raise HubError("the brief is empty: say what the worker does")
        root = self._root(project)
        folder = Path(orch["dir"]).expanduser()
        path = self._write_brief((folder if folder.is_absolute() else root / folder) / key, brief)
        try:
            with self._acting(by) as h:
                plan = dispatch.plan(by, tool, repo, key, path, orch, root, name=name, base=base, model=model or None)
                if not reuse:
                    self._check_unused(plan)
                run = dispatch.dispatch(h, plan, runner=self.runner, spawner=self.spawner, probe=self.probe)
                return {"name": run["name"]}
        except BaseException:
            if not self._has_run(path):
                path.unlink()
                with suppress(OSError):  # an earlier brief or report lives there
                    path.parent.rmdir()
            raise

    def _check_unused(self, plan: dispatch.Plan) -> None:
        branch = self.runner(["git", "-C", str(plan.repo), "rev-parse", "--verify", "--quiet",
                              f"refs/heads/{plan.branch}"], None, None, GIT_TIMEOUT, None)[0] == 0
        if branch or plan.cwd.exists():
            what = f"branch {plan.branch}" if branch else f"folder {plan.cwd}"
            raise HubError(f"{what} is already on {self.config.name}: go on in it with --reuse, or remove it there")

    def _has_run(self, brief: Path) -> bool:
        """Whether a run was made on the brief; when the hub cannot tell, it may have been."""
        try:
            with self._hub() as h:
                return any(transcript.brief_path(run) == str(brief) for run in dispatch.runs(h))
        except (HubError, sqlite3.Error):
            return True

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

    def lock(self, project: str, key: str) -> str:
        """The lock key of a ticket by the project's config."""
        orch = self._orchestration(project) if project in self.config.projects else None
        return f"{(orch or {}).get('lockKind') or 'ticket'}:{key}"

    def _root(self, project: str) -> Path:
        return Path(asf_config.find_project_root(str(self.config.projects[project])))

    def _orchestration(self, project: str) -> dict | None:
        return asf_config.orchestration_config(asf_config.load_config(str(self._root(project))))

    # ---------- what the home machine asks of another one ----------

    def check(self, project: str, tool: str, commit: str | None = None) -> dict:
        """How many workers still fit, or the `problem` that keeps this machine from taking the ticket."""
        try:
            repo, orch = self._project(project, tool)
            if commit:
                self._have(repo, commit)
        except HubError as exc:
            return {"slots": 0, "problem": str(exc)}
        with self._hub() as h:
            room = dispatch.room(h, resources.settings(orch), probe=self.probe)
        full = resources.enabled() and room.slots < 1
        return {"slots": room.slots, "repo": str(repo), "problem": f"no room: {room.reason()}" if full else ""}

    def _have(self, repo: Path, commit: str) -> None:
        """The clone holds the commit, fetched from origin when it is new."""
        for fetch in (True, False):
            try:
                self._git(repo, "cat-file", "-e", f"{commit}^{{commit}}")
                return
            except HubError:
                if fetch:
                    self._git(repo, "fetch", "--quiet", "origin")
        raise HubError(f"commit {commit[:12]} is not on origin: push it, or start from another one with --base")

    def doctor(self) -> list[str]:
        """What to mend before workers can be launched here, one line each."""
        found = [f"{tool} is not on PATH" for tool in self.config.tools
                 if not shutil.which(dispatch.tool_command(tool, "claude" if tool == "claude" else "agy"))]
        self._look_for_clones()
        for project in {**self.config.projects, **self.config.wanted}:
            try:
                self._project(project, None, look=False)
            except HubError as exc:
                found.append(f"{project}: {exc}")
        return found

    def clone(self, project: str, url: str) -> dict:
        """Clones a project that may run here to its listed path, else into the first of the roots, with the git access
        of this machine; an ssh address is also tried over https."""
        listed = self.config.projects.get(project)
        if listed is None and project not in self.config.wanted:
            raise HubError(f"{project} may not run on {self.config.name}")
        if listed is None and not self.config.roots:
            raise HubError(f"hosts.{self.config.name}.roots in hosts.json must name the folder for clones")
        target = listed or self.config.roots[0] / clones.address(url).rsplit("/", 1)[-1]
        if target.exists():
            raise HubError(f"{target} is already there")
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_name(f".{target.name}.{os.getpid()}")  # what breaks off is never taken for the clone
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
        end, reason = time.monotonic() + CLONE_SECONDS, ""
        for source in dict.fromkeys((url, url if re.match(r"(https?|file)://|/", url) else clones.over_https(url))):
            left = end - time.monotonic()
            if left < 5:
                break
            code, _, err = self.runner(["git", "clone", "--quiet", "--", source, str(draft)], None, env, left, None)
            if code == 0:
                draft.rename(target)
                self.config.projects[project] = target
                return {"folder": str(target)}
            shutil.rmtree(draft, ignore_errors=True)
            reason = ((err or "").strip().splitlines() or [f"exit code {code}"])[-1]
        raise HubError(f"git clone: {reason}; a big repository is better cloned by hand into {target}")

    def sync(self, after: int | None = None, names: list[str] | None = None) -> dict:
        """The live workers and those in `names`, and what workers and the hub itself said after message `after`;
        without it only the number of the last message."""
        with self._hub() as h:
            latest: dict[str, dict] = {}
            for run in dispatch.runs(h, limit=MAX_RUNS):
                latest.setdefault(run["name"], run)
            listed = {repo.name: project for project, repo in list(self.config.projects.items())}
            workers = []
            for run in latest.values():
                live = run["state"] in dispatch.ALIVE_STATES or dispatch.stopping(run)
                if live or run["name"] in (names or ()):
                    session = h.session(run["name"]) or {}
                    workers.append({**{k: run[k] for k in (
                        "id", "name", "tool", "key", "card", "project", "branch", "orchestrator", "started_at")},
                        "listed": listed.get(run["project"], run["project"]), "live": live, "state": session.get("state") or "idle", "status": session.get("status") or ""})
            last = h.last_id()  # before the messages are read: one that comes in between belongs to the next round
            if after is None:
                return {"workers": workers, "messages": [], "cursor": last}
            rows = [dict(r) for r in h.db.execute("SELECT * FROM messages WHERE id > ? ORDER BY id LIMIT ?",
                                                  (after, SYNC_MESSAGES))]
            said = [m for m in rows if m["sender"] in latest or (
                m["sender"] == SYSTEM and m["recipient"] not in latest and not CARRIED_RE.match(m["text"]))]
            return {"workers": workers, "messages": said, "cursor": rows[-1]["id"] if rows else last}

    def post(self, sender: str, to: str, text: str, kind: str = "update", ref: str = "", mode: str = "queue",
             project: str = "") -> dict:
        """A message from the home machine to a worker of this one."""
        with self._acting(sender) as h:
            dispatch.last_run(h, to)
            m = h.post(sender, text, to=to, project=project, kind=kind, ref=ref, system=sender == SYSTEM,
                       mode="steer" if mode == "interrupt" and sender not in (OWNER, SYSTEM) else mode)
            return {"id": m["id"]}

    def bundle(self, worker: str, base: str | None = None) -> dict:
        """The worker's branch as a git bundle on top of `base`, its report and the number of uncommitted files."""
        with self._hub() as h:
            run = dispatch.last_run(h, worker)
        report = Path(run["report"]) if run["report"] else None
        out: dict = {"branch": run["branch"], "head": "", "commits": 0, "dirty": 0, "bundle": "", "report": ""}
        if report and report.is_file():
            out["report"] = report.read_text(encoding="utf-8", errors="replace")[:MAX_REPORT]
        if not run["branch"]:
            return out
        folder = Path(run["cwd"])
        branch = f"refs/heads/{run['branch']}"
        known = [f"^{base}"] if base else ["--not", "--remotes=origin"]
        out["head"] = self._git(folder, "rev-parse", branch)
        out["commits"] = int(self._git(folder, "rev-list", "--count", branch, *known))
        out["dirty"] = len(self._git(folder, "status", "--porcelain").splitlines())
        if out["commits"]:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "branch.bundle"
                self._git(folder, "bundle", "create", str(path), branch, *known)
                if path.stat().st_size > MAX_BUNDLE:
                    raise HubError(f"the branch weighs more than {MAX_BUNDLE >> 20} MB: fetch it by hand")
                out["bundle"] = base64.b64encode(path.read_bytes()).decode()
        return out

    def done_since(self, method: str, params: dict, since: float) -> dict | None:
        """What a broken-off request had already done here; None when nothing, after a half-made launch is undone."""
        at = datetime.fromtimestamp(since, timezone.utc).isoformat(timespec="seconds")
        with self._hub() as h:
            if method == "dispatch":
                name = params.get("name") or ""
                run = self._run_since(h, name, at)
                if run and not self._started(h, run["id"]):
                    if not params.get("reuse", True):
                        self._remove_tree(h, run, params)
                    h.db.execute("DELETE FROM runs WHERE id = ?", (run["id"],))
                    return None
                return {"name": name} if run else None
            if method == "clone":
                return None  # a half-made folder makes the repeat refuse
            worker = str(params.get("worker") or params.get("to"))
            if method == "stop":
                run = dispatch.last_run(h, worker)
                told = h.db.execute("SELECT 1 FROM messages WHERE recipient = ? AND at >= ? AND kind = 'event' AND "
                                    "substr(text, 1, 8) = 'stopped '", (run["name"], at)).fetchone()
                done = run["state"] == "stopped" and (told or (run["ended_at"] or "") >= at)
                return {"name": worker, "state": "stopped"} if done else None
            sent = h.db.execute("SELECT id FROM messages WHERE recipient = ? AND at >= ? AND text = ? AND kind != 'event'",
                                (worker, at, params["text"].strip()[:MAX_TEXT])).fetchone()
            if method == "post":
                return {"id": sent["id"]} if sent else None
            run = self._run_since(h, worker, at)
            if run and not self._started(h, run["id"]):
                h.db.execute("DELETE FROM runs WHERE id = ?", (run["id"],))
                if sent:  # the repeat posts it again
                    h.db.execute("DELETE FROM messages WHERE id = ?", (sent["id"],))
                return None
            return {"how": "resume" if run else "message", "name": worker} if sent else None

    @staticmethod
    def _run_since(h: Hub, name: str, at: str) -> dict | None:
        row = h.db.execute("SELECT * FROM runs WHERE name = ? AND started_at >= ? ORDER BY id DESC LIMIT 1",
                           (name, at)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _started(h: Hub, run_id: int) -> bool:
        """Whether the run got its supervisor: one that has just started writes the worker's pid in a moment."""
        end = time.monotonic() + START_WAIT
        while True:
            run = dispatch.run_row(h, run_id)
            if run["pid"] or run["ended_at"] or dispatch.is_alive(run["supervisor_pid"]):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)

    def _remove_tree(self, h: Hub, run: dict, params: dict) -> None:
        """Removes the folder and the branch of a launch that died before its worker started, and only what is surely
        its own: the ticket is still held in its name, nobody else runs there and the branch is where it began. What
        is left makes the repeated launch refuse."""
        repo, base = self.config.projects.get(params.get("project", "")), params.get("base") or "HEAD"
        held = any(lock["key"] == run["key"] and lock["owner"] == run["name"] for lock in h.locks())
        others = h.db.execute("SELECT 1 FROM runs WHERE cwd = ? AND id != ? AND ended_at IS NULL LIMIT 1",
                              (run["cwd"], run["id"])).fetchone()
        if repo is None or not run["branch"] or not held or others:
            return
        branch = f"refs/heads/{run['branch']}"
        with suppress(HubError):  # it had not come that far, or the branch has moved on
            commit = self._git(repo, "rev-parse", "--verify", f"{base}^{{commit}}")
            if self._git(repo, "rev-parse", "--verify", branch) != commit:
                return
            if Path(run["cwd"]).exists():
                self._git(repo, "worktree", "remove", "--force", "--force", run["cwd"])
            self._git(repo, "update-ref", "-d", branch, commit)
