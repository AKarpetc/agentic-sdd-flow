"""The commands of scheduled runs: asf-hub schedule add, list, cancel, run, tick, install, uninstall, alarm and check."""
from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import asf_config

from . import dispatch, power, schedule
from .store import MIGRATIONS, Hub, HubError, stored_version

CORE_ROOT = Path(__file__).resolve().parents[2]
TICK_KEY = "schedule:tick"
STALE = timedelta(minutes=3)


def _waiting(h: Hub) -> list[datetime]:
    return [datetime.fromisoformat(row["next_at"]) for row in schedule.listing(h)]


def _sync(h: Hub) -> str:
    """Brings the wake alarms in line with the schedules; empty when there is nothing to say."""
    if not power.is_mac() or not power.RULE_FILE.exists():
        return ""
    return power.sync(_waiting(h), h.clock())


def _gaps(h: Hub) -> list[str]:
    """What would keep a waiting run from starting."""
    seen = h.db.execute("SELECT value FROM meta WHERE key = ?", (TICK_KEY,)).fetchone()
    out = []
    if not seen or h.clock() - datetime.fromisoformat(seen[0]) > STALE:
        out.append("the minute timer does not run: asf-hub schedule install")
    if power.is_mac() and not power.allowed():
        out.append("no wake alarm: a run starts only while the Mac is awake; asf-hub schedule alarm sets it up")
    return out


def _add(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    if args.brief:
        task = Path(args.brief).expanduser().read_text(encoding="utf-8")
    else:
        task = " ".join(args.words)
    root = Path(args.project_dir).expanduser().resolve() if args.project_dir else Path(asf_config.find_project_root())
    row = schedule.add(h, _name(args), args.at, args.key, task, root, args.repo or dispatch.git_top_level(),
                       every=args.every, tool=args.tool, model=args.model, worktree=args.worktree, base=args.base,
                       late=args.late)
    refused = _sync(h)
    return row, [schedule.line(row), *([f"! the wake alarm was not set: {refused}"] if refused else []),
                 *(f"! {gap}" for gap in _gaps(h))]


def _name(args: argparse.Namespace) -> str:
    if not args.as_:
        raise HubError(f"--as NAME is required: asf-hub schedule {args.verb} --as myapp-backend-claude ...")
    return args.as_


def _list(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    rows = schedule.listing(h, over=args.all)
    gaps = [f"! {gap}" for gap in _gaps(h)] if any(row["next_at"] for row in rows) else []
    return rows, [schedule.line(row) for row in rows] + gaps or ["nothing is scheduled"]


def _cancel(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    row = schedule.cancel(h, _name(args), args.id)
    refused = _sync(h)
    return row, [f"cancelled {row['key']}", *([f"! its wake alarm stays: {refused}"] if refused else [])]


def _run(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    run = schedule.run_now(h, args.id)
    return run, [f"started {run['name']}, log {run['log']}"]


def _tick(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    """The minute's work: hold the machine awake first, so it does not fall asleep under a launch."""
    if power.is_mac() and schedule.needs_awake(h):
        power.hold()
    said = [f"{h.clock().astimezone():%Y-%m-%d %H:%M} {line}" for line in schedule.tick(h)]
    h.db.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (TICK_KEY, h.clock().isoformat()))
    refused = _sync(h)
    return said, said + ([f"wake alarm refused: {refused}"] if refused else [])


def _install(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    said = power.install(CORE_ROOT)
    return said, [said]


def _uninstall(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    said = power.uninstall()
    return said, [said]


def _alarm(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    if not power.is_mac():
        raise HubError("the wake alarm is for macOS")
    command = power.rule_command()
    return {"command": command}, ["Run it once, with your password. It lets this user set and cancel wakes tagged "
                                  f"{power.TAG}, nothing else:", "", command]


def _check(h: Hub, args: argparse.Namespace) -> tuple[object, list[str]]:
    out = [f"! {gap}" for gap in _gaps(h)] or ["the minute timer runs" + (", the wake alarm is allowed" if power.is_mac() else "")]
    out += [f"! the timer does not find {tool}: run asf-hub schedule install from a shell that does"
            for tool in sorted(schedule.tools(h)) if not power.tool_found(tool)]
    if power.is_mac():
        plugged, shut = power.supply()
        out += [f"wake set for {moment.astimezone():%Y-%m-%d %H:%M}" for moment in sorted(power.alarms())]
        out += ["! on battery: plug the Mac in for the night"] * (not plugged)
        out += ["! the lid is shut: a Mac may go back to sleep; leave it open"] * shut
    return out, out


Verb = Callable[[Hub, argparse.Namespace], "tuple[object, list[str]]"]
VERBS: dict[str, tuple[Verb, str]] = {
    "list": (_list, "the waiting schedules (the default); --all adds the ones that are over"),
    "add": (_add, 'schedule add --as NAME --at "00:00" [--every day] --key KEY "task": start a task at its time'),
    "cancel": (_cancel, "cancel ID --as NAME: take a schedule out; a run it started goes on"),
    "run": (_run, "run ID: start its task now; its own time stays"),
    "check": (_check, "what would keep a run from starting: the timer, the wake alarm, the charger, the lid"),
    "install": (_install, "start the minute timer (a launchd agent; elsewhere prints the cron line)"),
    "alarm": (_alarm, "print the command that lets the hub wake this Mac; you run it once with your password"),
    "uninstall": (_uninstall, "stop the minute timer"),
    "tick": (_tick, "one minute's work: start what is due (the timer runs it)")}


def _handler(verb: str, emit: Callable[..., None]) -> Callable[[argparse.Namespace], int]:
    def handle(args: argparse.Namespace) -> int:
        if verb == "tick" and (stored_version() or len(MIGRATIONS)) < len(MIGRATIONS):
            # The timer runs the newest checkout: migrating here would shut out sessions that still run an older plugin.
            print("skipped: the hub belongs to an older plugin; a session of the new one updates it")
            return 0
        h = Hub()
        try:
            data, lines = VERBS[verb][0](h, args)
        finally:
            h.close()
        emit(args, data, lines)
        return 1 if verb == "check" and any(line.startswith("!") for line in lines) else 0
    return handle


def register(sub: argparse._SubParsersAction, command: Callable[..., argparse.ArgumentParser],
             emit: Callable[..., None]) -> None:
    top = command(sub, "schedule", "runs that start at their time with nobody at the keyboard: " + ", ".join(VERBS),
                  _handler("list", emit))
    top.add_argument("--all", action="store_true", help="also the schedules that are over")
    verbs = top.add_subparsers(dest="verb", metavar="ACTION")
    parsers = {verb: command(verbs, verb, help_, _handler(verb, emit)) for verb, (_, help_) in VERBS.items()}
    parsers["list"].add_argument("--all", action="store_true", default=argparse.SUPPRESS)
    for verb in ("cancel", "run"):
        parsers[verb].add_argument("id", type=int, help="the number in brackets of asf-hub schedule list")
    c = parsers["add"]
    c.add_argument("words", nargs="*", help="the task")
    c.add_argument("--at", required=True, help="HH:MM, its next occurrence in local time, or YYYY-MM-DD HH:MM")
    c.add_argument("--every", help="day, weekdays or days like mon,thu (default: once)")
    c.add_argument("--key", required=True, help="ticket or a short name, up to 30 characters")
    c.add_argument("--brief", help="a file with the task instead of words; it is read now")
    c.add_argument("--late", default=schedule.LATE, help="how long after its time it may still start (default: 2h)")
    c.add_argument("--project-dir", help="the project whose config to use (default: found from here)")
    c.add_argument("--repo", help="the repository to work in (default: the current git top-level)")
    c.add_argument("--tool", default="claude", choices=dispatch.TOOLS)
    c.add_argument("--model", help="model for the run (default: from the config)")
    c.add_argument("--worktree", action="store_true", help="work in a worktree of its own, for a run that changes code")
    c.add_argument("--base", default="HEAD", help="with --worktree: the start point of its branch")
