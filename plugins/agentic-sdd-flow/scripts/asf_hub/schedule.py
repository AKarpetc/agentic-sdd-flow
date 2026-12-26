"""Scheduled runs: a task the hub starts at its time as a worker of the owner, with nobody at the keyboard.

`tick` runs every minute and holds no state of its own. A run that cannot start is tried again until it is too late, then
missed with a note. What it launches is an ordinary run: log, report, questions and stop work as for any worker."""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from datetime import time as day_time
from pathlib import Path

import asf_config

from . import dispatch, notes, redact, resources
from .store import OWNER, SYSTEM, Hub, HubError, check_name, local_time, parse_ttl

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FULL = {f"{name}day": short for name, short in zip(("mon", "tues", "wednes", "thurs", "fri", "satur", "sun"), DAYS)}
EVERY = {"day": DAYS, "weekdays": DAYS[:5]}
TIME_RE = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)\Z")
KEY_RE = re.compile(r"[A-Za-z0-9._-]{1,30}\Z")
MAX_TASK = 20_000
LATE = "2h"
TOOL_COMMAND = {"claude": "claude", "antigravity": "agy"}
NEAR = timedelta(minutes=5)
MISSED_SHOWN = timedelta(hours=24)
SLEPT = "the machine was off or asleep, or its minute timer is not installed"

Launch = Callable[[Hub, dispatch.Plan], dict]

BRIEF = """# {key}: scheduled run

{author} scheduled this for {due}; it started at {now}.

## Task

{task}

## Nobody is at the keyboard

- The machine may have been woken for this run: the network and the VPN can take minutes to come back. Try a host again for
  10 minutes before you call it unreachable.
- Do not stop at a question. Post it with hub_post kind=question to={owner}: it reaches the owner in Telegram. Until an
  answer comes, go on with another part, or take the option that is easiest to undo and write it down. Give the task
  up only when no option is left and a wrong choice would be costly.
- A call the permission check refuses stays refused: do not reach the same effect another way. Go on with the rest and name it
  in the report under Not done.
- Nothing you started keeps running after you: stop load, jobs and processes, release locks.
- At the end, besides the report, leave hub_note title="{key}: <the outcome in a few words>" with a link to {report}. The owner
  reads it in the morning.
"""


def _time(value: str) -> day_time:
    found = TIME_RE.match(value.strip())
    if not found:
        raise HubError(f'time "{value}": HH:MM, or YYYY-MM-DD HH:MM for one run on a date')
    return day_time(int(found.group(1)), int(found.group(2)))


def _days(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    names = EVERY.get(value.strip().lower()) or tuple(
        FULL.get(d.strip().lower(), d.strip().lower()) for d in value.split(","))
    if not set(names) <= set(DAYS):
        raise HubError(f'--every "{value}": day, weekdays or days like mon,thu')
    return tuple(d for d in DAYS if d in names)


def _local(day: date, at: day_time) -> datetime:
    """This local time as a moment. Through the timestamp: astimezone() alone is an hour off in the hour spring skips."""
    return datetime.fromtimestamp(datetime.combine(day, at).timestamp(), timezone.utc).astimezone()


def _next(after: datetime, at: day_time, days: tuple[str, ...] = DAYS) -> datetime:
    """The first moment after `after` with this local time on one of the days."""
    today: date = after.astimezone().date()
    for ahead in range(9):
        moment = _local(today + timedelta(days=ahead), at)
        if moment > after and DAYS[moment.weekday()] in days:
            return moment
    raise HubError("no such day")


def _first(now: datetime, at: str, days: tuple[str, ...]) -> tuple[datetime, str]:
    """The first moment of a new schedule and its time of day as HH:MM."""
    day, _, clock = at.strip().rpartition(" ")
    moment_of_day = _time(clock)
    if not day:
        return _next(now, moment_of_day, days or DAYS), f"{moment_of_day:%H:%M}"
    if days:
        raise HubError("with --every give the time alone: HH:MM")
    try:
        moment = _local(date.fromisoformat(day.strip()), moment_of_day)
    except ValueError:
        raise HubError(f'date "{day}": YYYY-MM-DD HH:MM') from None
    if moment <= now:
        raise HubError(f"{at} has passed")
    return moment, f"{moment_of_day:%H:%M}"


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _orchestration(root: str | Path) -> dict | None:
    return asf_config.orchestration_config(asf_config.load_config(str(root)))


def _plan(row: dict, key: str, brief: Path) -> dispatch.Plan:
    return dispatch.plan(OWNER, row["tool"], row["repo"], key, brief, _orchestration(row["root"]), row["root"],
                         base=row["base"], no_worktree=not row["worktree"], model=row["model"] or None)


def _refuse_worker() -> None:
    if os.environ.get("ASF_HUB_WORKER"):
        raise HubError("a worker does not schedule, start or cancel runs: ask the owner or the orchestrator")


def tools(h: Hub) -> set[str]:
    """The programs the waiting schedules start; claude when none waits."""
    out = set()
    for row in listing(h):
        configured = ((_orchestration(row["root"]) or {}).get("tools") or {}).get(row["tool"]) or {}
        out.add(dispatch.tool_command(row["tool"], str(configured.get("command") or TOOL_COMMAND[row["tool"]])))
    return out or {"claude"}


def add(h: Hub, by: str, at: str, key: str, task: str, root: Path | str, repo: Path | str, every: str | None = None,
        tool: str = "claude", model: str | None = None, worktree: bool = False, base: str = "HEAD",
        late: str = LATE) -> dict:
    """A new schedule; everything a launch checks is checked now, while somebody can still fix it."""
    by, task, days = check_name(by), str(task or "").strip(), _days(every)
    _refuse_worker()
    if not task:
        raise HubError("the task is empty: say what to do and when it is done")
    if len(task) > MAX_TASK:
        raise HubError(f"the task is longer than {MAX_TASK} characters: put it into a document and name its path")
    if redact.contains_secret(task):
        raise HubError("the task holds something like a password or a token: say where it is kept instead")
    if not KEY_RE.match(key):
        raise HubError(f'key "{key}": letters, digits and ".-_", up to 30 characters — e.g. ABC-123')
    parse_ttl(late)
    moment, clock = _first(h.clock(), at, days)
    row = {"key": key, "root": str(Path(root).expanduser().resolve()), "repo": str(Path(repo).expanduser().resolve()),
           "tool": tool, "model": model or "", "worktree": int(worktree), "base": base, "task": task,
           "days": ",".join(days), "at": clock, "late": late, "next_at": _iso(moment), "author": by}
    with tempfile.NamedTemporaryFile(suffix=".md") as brief:
        row["project"] = _plan(row, _run_key(key, moment), Path(brief.name)).project
    if worktree:
        code, _, err = dispatch.subprocess_runner(["git", "-C", row["repo"], "rev-parse", "--verify", "--quiet",
                                                   "--end-of-options", f"{base}^{{commit}}"], None, None, dispatch.GIT_TIMEOUT)
        if code != 0:
            raise HubError(f'base "{base}": no such commit in {row["repo"]} {err.strip()}'.rstrip())
    with h._tx() as db:
        h._ensure(db, by)
        same = db.execute("SELECT id FROM schedules WHERE lower(key) = lower(?) AND project = ? AND next_at = ?",
                          (key, row["project"], row["next_at"])).fetchone()
        if same:
            raise HubError(f"schedule {same['id']} starts {key} at that time already: cancel it first")
        row["created_at"] = h._now()
        cur = db.execute(f"INSERT INTO schedules ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", (*row.values(),))
    return get(h, int(cur.lastrowid or 0))


def _with_run(h: Hub, row: sqlite3.Row) -> dict:
    out: dict = {name: row[name] for name in row.keys()}
    run = h.db.execute("SELECT * FROM runs WHERE id = ?", (row["last_run"],)).fetchone() if row["last_run"] else None
    out["run"] = dict(run) if run else None
    return out


def get(h: Hub, schedule_id: int) -> dict:
    row = h.db.execute("SELECT * FROM schedules WHERE id = ?", (int(schedule_id),)).fetchone()
    if not row:
        raise HubError(f"no schedule {schedule_id}: list them with asf-hub schedule list")
    return _with_run(h, row)


def listing(h: Hub, projects: list[str] | None = None, over: bool = False) -> list[dict]:
    """The waiting schedules, the nearest first; with `over` also those that will not start again."""
    rows = h.db.execute("SELECT * FROM schedules ORDER BY next_at IS NULL, next_at, id DESC").fetchall()
    return [_with_run(h, row) for row in rows if (over or row["next_at"]) and (not projects or row["project"] in projects)]


def missed(h: Hub, projects: list[str] | None = None) -> list[dict]:
    """The schedules whose latest time was missed in the last day."""
    since = _iso(h.clock() - MISSED_SHOWN)
    return [row for row in listing(h, projects, over=True)
            if row["outcome"].startswith("missed") and (row["last_due"] or "") >= since]


def cancel(h: Hub, by: str, schedule_id: int) -> dict:
    """Takes a waiting schedule out; a run it started goes on."""
    _refuse_worker()
    done = h.db.execute("UPDATE schedules SET next_at = NULL, outcome = ? WHERE id = ? AND next_at IS NOT NULL",
                        (f"cancelled by {check_name(by)}", int(schedule_id))).rowcount
    if not done:
        raise HubError(f"no waiting schedule {schedule_id}: list them with asf-hub schedule list")
    return get(h, schedule_id)


def _run_key(key: str, moment: datetime) -> str:
    return f"{key}-{moment.astimezone():%m%d-%H%M}"


def _start(h: Hub, row: dict, moment: datetime, launch: Launch) -> dict:
    """Writes the brief and launches the worker; a launch an interrupted tick has already made is returned instead."""
    key = _run_key(row["key"], moment)
    folder = dispatch._under((_orchestration(row["root"]) or {}).get("dir") or "temp/plans/orchestrate", Path(row["root"])) / key
    folder.mkdir(parents=True, exist_ok=True)
    brief = folder / "brief.md"
    brief.write_text(BRIEF.format(key=key, author=row["author"], due=f"{moment.astimezone():%Y-%m-%d %H:%M}",
                                  now=f"{h.clock().astimezone():%Y-%m-%d %H:%M}", task=row["task"], owner=OWNER,
                                  report=folder / "report.md"), encoding="utf-8")
    plan = _plan(row, key, brief)
    found = h.db.execute("SELECT * FROM runs WHERE name = ? AND state != 'failed' AND started_at >= ? "
                         "ORDER BY id DESC LIMIT 1", (plan.name, _iso(moment))).fetchone()
    before = dict(found) if found else None
    if before and before["state"] == "starting" and not before["pid"]:
        if dispatch.live_run(h, plan.name):
            raise HubError("its launch is still in progress")
        before = None
    return before or launch(h, plan)


def _settle(h: Hub, row: dict, outcome: str, run_id: int | None = None) -> None:
    """Closes this time and sets the next one, unless the schedule was changed meanwhile."""
    days = tuple(d for d in row["days"].split(",") if d)
    following = _iso(_next(h.clock(), _time(row["at"]), days)) if days else None
    if run_id is not None:
        h.db.execute("UPDATE schedules SET last_run = ? WHERE id = ?", (run_id, row["id"]))
    h.db.execute("UPDATE schedules SET next_at = ?, last_due = ?, outcome = ? WHERE id = ? AND next_at = ?",
                 (following, row["next_at"], outcome, row["id"], row["next_at"]))


def _miss(h: Hub, row: dict, moment: datetime) -> str:
    why = row["outcome"].partition("waiting: ")[2] or SLEPT
    key = _run_key(row["key"], moment)
    said = f"missed {key}: {why}"
    try:
        notes.add(h, SYSTEM, f"{moment.astimezone():%Y} {key} did not run", project=row["project"], ref=row["key"],
                  cwd=row["root"], text=f"Scheduled for {moment.astimezone():%Y-%m-%d %H:%M}, could start until "
                                        f"{row['late']} later. Reason: {redact.scrub(why)}")
    except HubError as exc:
        said += f" (no note: {exc})"
    _settle(h, row, f"missed: {why}")
    return said


def _fire(h: Hub, row: dict, launch: Launch) -> str | None:
    """One due schedule: launched, missed, or left waiting with the reason."""
    due, row = row["next_at"], get(h, row["id"])
    if row["next_at"] != due:
        return None  # cancelled while another run was being launched
    moment = datetime.fromisoformat(due)
    if h.clock() - moment > parse_ttl(row["late"]):
        return _miss(h, row, moment)
    try:
        _refuse_second(h, row)
        run = _start(h, row, moment, launch)
    except Exception as exc:  # noqa: BLE001 — whatever holds it back is recorded, and the next minute tries again
        h.db.execute("UPDATE schedules SET outcome = ? WHERE id = ? AND next_at = ?",
                     (f"waiting: {str(exc) or type(exc).__name__}"[:500], row["id"], row["next_at"]))
        return None
    _settle(h, row, "started", run["id"])
    return f"started {run['name']}"


def _working(h: Hub, row: dict) -> bool:
    """Whether the schedule's last run still works; a pid from before the last restart belongs to somebody else."""
    run = dispatch.live_run(h, row["run"]["name"]) if row["run"] else None
    return run is not None and dispatch._since_boot(run, resources.probe().boot)


def _refuse_second(h: Hub, row: dict) -> None:
    if _working(h, row):
        raise HubError(f"its last run {row['run']['name']} still works")


def tick(h: Hub, launch: Launch = dispatch.dispatch) -> list[str]:
    """Starts what is due; returns a line for each run started or missed."""
    now = _iso(h.clock())
    said = []
    for row in listing(h):
        if row["next_at"] > now:
            continue
        try:
            said.append(_fire(h, row, launch))
        except Exception as exc:  # noqa: BLE001 — the other schedules go on, and the next minute tries this one again
            said.append(f"{row['key']}: {exc}")
    return [text for text in said if text]


def run_now(h: Hub, schedule_id: int, launch: Launch = dispatch.dispatch) -> dict:
    """Starts the schedule's task at once; its own time stays."""
    _refuse_worker()
    row = get(h, schedule_id)
    _refuse_second(h, row)
    run = _start(h, row, h.clock(), launch)
    h.db.execute("UPDATE schedules SET last_run = ? WHERE id = ?", (run["id"], row["id"]))
    return run


def needs_awake(h: Hub) -> bool:
    """True from shortly before a run is due until it ends."""
    soon = _iso(h.clock() + NEAR)
    return any((row["next_at"] and row["next_at"] <= soon) or _working(h, row) for row in listing(h, over=True))


def line(row: dict) -> str:
    """One schedule as a terminal line."""
    when = local_time(row["next_at"]) if row["next_at"] else "over"
    every = f" every {row['days']}" if row["days"] else ""
    run = f" · last run #{row['run']['id']} {row['run']['state']}, report {row['run']['report']}" if row["run"] else ""
    said = f" · {row['outcome']}" if row["outcome"] and row["outcome"] != "started" else ""
    return f"[{row['id']}] {row['key']} {when}{every} ({row['project']}, {row['tool']}, by {row['author']}){said}{run}"
