"""Worker context relay: measure the window, hand the work over, start a fresh successor."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import memory
from .store import SYSTEM, Hub, HubError

BIG_WINDOW = 1_000_000
GIT_TIMEOUT = 30
LOG_TAIL_LINES = 40
RECENT_POSTS = 5
BRIEF_RE = re.compile(r"Read the brief (\S+) first")
RELAY_MARK = "\n\n## Relay\n"
SUPERVISOR_MARK = "written by the supervisor"
SECRET_FILES = (":(exclude,glob)**/.env", ":(exclude,glob)**/.env.*")
HANDOFF_PROMPT = """Your context window is nearly full: your work passes to a fresh session now. Do not go on with the task.
Write the handoff to {path} with these sections: ## Done (with commit hashes), ## In progress (what is started, which
files), ## Next (the steps in order), ## Decisions (what was decided and why), ## Open questions, ## How to check
(the build and test commands that work). Commit nothing: the supervisor commits unfinished work.
Then post it: hub_post kind=done ref={path} text "handoff written"."""


def window(model: str, windows: dict, used: int) -> int:
    """The window of the model: the longest configured key found in its name, else the default; a log that
    already used more than that means the big window."""
    keys = sorted((k for k in windows if k != "default" and k in (model or "")), key=len, reverse=True)
    size = int(windows[keys[0]] if keys else windows.get("default", 200000))
    return BIG_WINDOW if used > size else size


def fill(ctx: dict, windows: dict) -> float:
    """The share of the window in use, 0..1."""
    size = ctx.get("size") or window(ctx.get("model") or "", windows, int(ctx.get("used") or 0))
    return int(ctx.get("used") or 0) / size if size else 0.0


def enabled(orch: dict | None) -> bool:
    """True when the orchestration block asks for relay: a threshold above 0."""
    return bool(orch) and float(((orch or {}).get("relay") or {}).get("at") or 0) > 0


@dataclass
class Link:
    """One worker run in a relay chain: its number, where it started, where its handoff goes."""

    run: dict
    n: int
    start_head: str
    report_mtime: float | None
    handoff: Path
    since: int
    started: float


def _git(cwd: str, *argv: str) -> str:
    try:
        out = subprocess.run(["git", "-C", cwd, *argv], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def ticket_dir(run: dict) -> Path:
    """The ticket folder next to the report: briefs, handoffs, the report."""
    return Path(run["report"]).parent


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def begin(h: Hub, run: dict) -> Link:
    """The link this run is: one after the newest handoff of the ticket, so resumed or re-dispatched runs that
    handed nothing over do not count."""
    numbers = [int(m.group(1)) for f in ticket_dir(run).glob("handoff-*.md")
               for m in [re.fullmatch(r"handoff-(\d+)\.md", f.name)] if m]
    n = max(numbers, default=0) + 1
    since = h.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
    return Link(run=run, n=n, start_head=_git(run["cwd"], "rev-parse", "HEAD"),
                report_mtime=_mtime(Path(run["report"])), handoff=ticket_dir(run) / f"handoff-{n}.md",
                since=int(since), started=time.time())


def worker_finished(h: Hub, link: Link) -> bool:
    """True when the worker finished its ticket in this link: state done, or a done that is not the handoff."""
    if (h.session(link.run["name"]) or {}).get("state") == "done":
        return True
    return h.db.execute("SELECT 1 FROM messages WHERE id > ? AND sender = ? AND kind = 'done' AND ref != ? LIMIT 1",
                        (link.since, link.run["name"], str(link.handoff))).fetchone() is not None


def clear_interrupts(h: Hub, link: Link) -> None:
    """Marks the relay's own interrupts read, so the successor under the same name never ends its turn on them."""
    with h._tx() as db:
        db.execute("INSERT OR IGNORE INTO reads (session, message_id, at) SELECT recipient, id, ? FROM messages "
                   "WHERE sender = ? AND recipient = ? AND id > ?",
                   (h._now(), SYSTEM, link.run["name"], link.since))


def handoff_done(h: Hub, link: Link) -> bool:
    """True once the worker posted done with this link's handoff as ref."""
    return h.db.execute("SELECT 1 FROM messages WHERE id > ? AND sender = ? AND kind = 'done' AND ref = ? LIMIT 1",
                        (link.since, link.run["name"], str(link.handoff))).fetchone() is not None


def _wip_message(link: Link) -> str:
    return f"{link.run['card']}: WIP handoff {link.n}"


def wip_commit(link: Link) -> str | None:
    """Commits whatever the worker left uncommitted, never .env files or the ticket folder even when the worker
    staged them; None when the tree is clean or the commit fails."""
    cwd = link.run["cwd"]
    spec = ["--", "."] + list(SECRET_FILES) + _outside_ticket(link.run)
    if not _git(cwd, "status", "--porcelain", *spec):
        return None
    ident = [] if _git(cwd, "config", "user.email") else ["-c", "user.name=asf-hub", "-c", "user.email=asf-hub@localhost"]
    _git(cwd, "add", "-A", *spec)
    kept_out = [s.replace(":(exclude,glob)", ":(glob)").replace(":(exclude)", ":(literal)") for s in spec[2:]]
    if kept_out:
        _git(cwd, "reset", "-q", "HEAD", "--", *kept_out)
    if not _git(cwd, "diff", "--cached", "--name-only"):
        return None
    try:
        out = subprocess.run(["git", "-C", cwd, *ident, "commit", "-q", "-m", _wip_message(link)],
                             capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _git(cwd, "rev-parse", "HEAD") if out.returncode == 0 else None


def _outside_ticket(run: dict) -> list[str]:
    """A pathspec that leaves out the ticket folder (briefs, handoffs, report) when it lies inside the repository."""
    top = _git(run["cwd"], "rev-parse", "--show-toplevel")
    if not top:
        return []
    try:
        rel = Path(os.path.realpath(ticket_dir(run))).relative_to(os.path.realpath(top))
    except ValueError:
        return []
    return [f":(exclude){rel.as_posix()}"]


def _tail(path: Path, lines: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def fallback_handoff(h: Hub, link: Link, log: Path) -> None:
    """The handoff the supervisor writes when the worker did not: commits, open changes, its last posts, the log."""
    cwd, name = link.run["cwd"], link.run["name"]
    commits = _git(cwd, "log", "--oneline", f"{link.start_head}..HEAD") if link.start_head else ""
    posts = [f"- {r['kind']}: {r['text']}" for r in h.db.execute(
        "SELECT kind, text FROM messages WHERE sender = ? ORDER BY id DESC LIMIT ?", (name, RECENT_POSTS))]
    notes = ["## Last posts of the worker", "\n".join(reversed(posts)) or "none", "",
             "## Log tail", "```", _tail(log, LOG_TAIL_LINES), "```", ""]
    link.handoff.parent.mkdir(parents=True, exist_ok=True)
    mtime = _mtime(link.handoff)
    if mtime is not None and mtime >= link.started and link.handoff.stat().st_size > 0:
        with open(link.handoff, "a", encoding="utf-8") as out:
            out.write("\n\n## Supervisor notes\n\nThe worker did not confirm this handoff in the hub.\n\n"
                      + "\n".join(notes))
        return
    link.handoff.write_text("\n".join([
        f"# Handoff {link.n} — {link.run['card']} ({SUPERVISOR_MARK}: the worker wrote none)", "",
        "## Done", commits or "nothing committed in this link", "",
        "## In progress", _git(cwd, "status", "--short") or "no open changes", "",
        "## Next", "Read the brief and the log tail below, check the state of the code, then go on with the task.", "",
        *notes]), encoding="utf-8")


def _done(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(r"^## Done\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return found.group(1).strip() if found else ""


def progressed(link: Link, previous: Path | None) -> bool:
    """Real commits in this link, a changed report, or a Done line the previous handoff did not have; case and
    spacing do not count."""
    cwd = link.run["cwd"]
    subjects = _git(cwd, "log", "--format=%s", f"{link.start_head}..HEAD").splitlines() if link.start_head else []
    if any(s and s != _wip_message(link) for s in subjects):
        return True
    if _mtime(Path(link.run["report"])) != link.report_mtime:
        return True
    before, now = _done(previous), _done(link.handoff)
    if previous is None or now is None or before is None or _by_supervisor(link.handoff):
        return False
    old, new = _done_lines(before), _done_lines(now)
    return bool(new - old)


def _by_supervisor(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return SUPERVISOR_MARK in f.readline()
    except OSError:
        return False


def _done_lines(section: str) -> set[str]:
    return {" ".join(line.split()).casefold() for line in section.splitlines() if line.strip()}


def original_brief(run: dict) -> Path:
    """The brief the run was started with, else the ticket's brief.md."""
    try:
        argv = json.loads(run["argv"] or "[]")
    except ValueError:
        argv = []
    for arg in argv:
        found = BRIEF_RE.search(str(arg))
        if found:
            return Path(found.group(1))
    return ticket_dir(run) / "brief.md"


def successor_brief(link: Link, brief: Path, recall: str) -> Path:
    """brief-r<N+1>.md: the task brief, the relay note with the handoff, and memory when recall found some."""
    try:
        text = brief.read_text(encoding="utf-8").split(RELAY_MARK)[0].rstrip()
    except OSError:
        text = f"# {link.run['card']}"
    path = ticket_dir(link.run) / f"brief-r{link.n + 1}.md"
    parts = [text, RELAY_MARK.strip(), "",
             f"You continue the work of a previous worker. Handoff: {link.handoff}. Do not redo what is done; "
             "start with Next."]
    if recall:
        parts += ["", "## Memory\n" + recall.strip()]
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def _recall(run: dict, brief: Path) -> str:
    mem = memory.Memory.open_existing()
    if mem is None:
        return ""
    try:
        query = brief.read_text(encoding="utf-8", errors="replace")[:300]
        return "\n".join(memory.render(r) for r in mem.recall(query, memory.scope_for(run["cwd"])))
    except (OSError, ValueError):
        return ""
    finally:
        mem.close()


def _argv_value(run: dict, flag: str) -> str | None:
    try:
        argv = [str(a) for a in json.loads(run["argv"] or "[]")]
    except ValueError:
        return None
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


def _block(h: Hub, run: dict, reason: str) -> dict:
    h.set_status(run["name"], "blocked", f"relay stopped: {reason}")
    h.post(SYSTEM, f"relay stopped for {run['name']}: {reason}", to=run["orchestrator"], project=run["project"],
           kind="alert", ref=run["card"], mode="steer", system=True)
    return {"state": "blocked", "reason": reason}


def finish(h: Hub, link: Link, orch: dict, spawner: Callable[..., int], fill_share: float) -> dict:
    """After the handoff turn: commit what is left, stop the chain when it loops or is long, else start the
    successor in the same folder and tell the orchestrator."""
    from . import dispatch  # imported here: dispatch imports this module

    run = dispatch.run_row(h, link.run["id"])
    if run["state"] == "stopped":
        return {"state": "stopped"}
    wip_commit(link)
    most = int(((orch.get("relay") or {}).get("max")) or 5)
    if link.n >= most:
        return _block(h, run, f"link limit {most} reached")
    if link.n > 1 and not progressed(link, ticket_dir(run) / f"handoff-{link.n - 1}.md"):
        return _block(h, run, f"no progress since handoff {link.n - 1}")
    try:
        base = original_brief(run)
        brief = successor_brief(link, base, _recall(run, base))
        p = dispatch.plan(orchestrator=run["orchestrator"], tool=run["tool"], repo=Path(run["cwd"]), key=run["card"],
                          brief=brief, orch=orch, project_root=ticket_dir(run), name=run["name"], no_worktree=True,
                          model=_argv_value(run, "--model"))
        p = dataclasses.replace(p, project=run["project"], report=Path(run["report"]), branch=run.get("branch") or "")
        new = dispatch.dispatch(h, p, spawner=spawner, replaces=run["id"])
    except (HubError, OSError) as exc:
        return _block(h, run, f"successor did not start: {exc}")
    h.post(SYSTEM, f"relay {link.n} → {link.n + 1}: context {round(fill_share * 100)}%; {run['name']} continues "
           f"from {link.handoff}", to=run["orchestrator"], project=run["project"], kind="event", ref=run["card"],
           system=True)
    return {"state": "relayed", "run": new}
