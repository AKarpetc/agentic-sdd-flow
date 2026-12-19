"""Hub CLI for people and agents: feed, join, post, read, status, who, sessions, claim, release, locks, mcp.

Other hub modules add their commands through a `register(sub)` function called from `build_parser`."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Callable
from functools import wraps

from . import mcp, store
from .store import Hub, HubBusy, HubError

EXIT_ERROR, EXIT_BUSY = 1, 3
Handler = Callable[[argparse.Namespace], int]


def emit(args: argparse.Namespace, data: object, lines: list[str], empty: str = "") -> None:
    """Prints `data` as JSON with --json, otherwise the lines (or `empty` when there are none)."""
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    for line in lines:
        print(line)
    if not lines and empty:
        print(empty)


def command(sub: argparse._SubParsersAction, name: str, help_: str, handler: Handler) -> argparse.ArgumentParser:
    """A subcommand that also accepts --json and --as after its name."""
    c = sub.add_parser(name, help=help_, description=help_)
    c.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    c.add_argument("--as", dest="as_", metavar="NAME", default=argparse.SUPPRESS,
                   help="your session name: <project>-<role>-<tool>")
    c.set_defaults(handler=handler)
    return c


def uses_hub(fn: Callable[[Hub, argparse.Namespace], int]) -> Handler:
    """Opens the hub for one command and closes it afterwards."""
    @wraps(fn)
    def run(args: argparse.Namespace) -> int:
        hub = Hub()
        try:
            return fn(hub, args)
        finally:
            hub.close()
    return run


def need_name(args: argparse.Namespace, action: str) -> str:
    """The --as session name; a HubError naming the command when it is missing."""
    if not args.as_:
        raise HubError(f"--as NAME is required: asf-hub {action} --as myapp-backend-claude ...")
    return args.as_


def _touch(hub: Hub, args: argparse.Namespace) -> None:
    """Marks the --as session as seen, when one is given."""
    if args.as_:
        hub.touch(args.as_)


@uses_hub
def _join(hub: Hub, args: argparse.Namespace) -> int:
    s = hub.join(need_name(args, "join"), args.tool, args.project, args.task)
    emit(args, s, [store.session_line(s)])
    return 0


@uses_hub
def _post(hub: Hub, args: argparse.Namespace) -> int:
    m = hub.post(need_name(args, "post"), " ".join(args.text), args.to, args.project, args.kind, args.ref)
    emit(args, m, [store.message_line(m)])
    return 0


@uses_hub
def _read(hub: Hub, args: argparse.Namespace) -> int:
    got = hub.read(need_name(args, "read"), args.all, args.project)
    lines = [f"Personal unread: {got['personal_unread']}"] + [store.message_line(m) for m in got["messages"]]
    emit(args, got, lines if got["messages"] else [*lines, "no new messages"])
    return 0


@uses_hub
def _status(hub: Hub, args: argparse.Namespace) -> int:
    if args.state is not None or args.text is not None:
        s = hub.set_status(need_name(args, "status"), args.state, args.text)
        emit(args, s, [store.session_line(s)])
        return 0
    _touch(hub, args)
    rows = hub.sessions(args.name or args.as_)
    emit(args, rows, [store.session_line(s) for s in rows], "no sessions")
    return 0


@uses_hub
def _who(hub: Hub, args: argparse.Namespace) -> int:
    _touch(hub, args)
    rows = hub.sessions()
    emit(args, rows, [store.session_line(s) for s in rows], "no sessions")
    return 0


@uses_hub
def _sessions(hub: Hub, args: argparse.Namespace) -> int:
    _touch(hub, args)
    rows = hub.sessions(args.name)
    emit(args, rows, [store.session_line(s) for s in rows], "no sessions")
    return 0


@uses_hub
def _claim(hub: Hub, args: argparse.Namespace) -> int:
    lk = hub.claim(need_name(args, "claim"), args.key, args.ttl, args.note)
    emit(args, lk, ["lock: " + store.lock_line(lk)])
    return 0


@uses_hub
def _release(hub: Hub, args: argparse.Namespace) -> int:
    r = hub.release(need_name(args, "release"), args.key, args.force)
    emit(args, r, [f"released: {r['released']}" + (f" (held by {r['owner']})" if r["forced"] else "")])
    return 0


@uses_hub
def _locks(hub: Hub, args: argparse.Namespace) -> int:
    _touch(hub, args)
    rows = hub.locks()
    emit(args, rows, [store.lock_line(lk) for lk in rows], "no locks")
    return 0


@uses_hub
def _feed(hub: Hub, args: argparse.Namespace) -> int:
    _touch(hub, args)
    feed, sessions, locks = hub.feed(), hub.sessions(), hub.locks()
    online = [s for s in sessions if s["presence"] == "online"]
    if args.json:
        print(json.dumps({"messages": feed, "online": online, "locks": locks}, ensure_ascii=False, indent=2))
        return 0
    print(f"Feed (last {store.FEED_LIMIT}):")
    for m in feed:
        print("  " + store.message_line(m))
    if not feed:
        print("  empty")
    print(f"\nOnline (< {int(store.ONLINE.total_seconds() // 60)} min): {len(online)}")
    for s in online:
        print("  " + store.session_line(s))
    print(f"\nLocks: {len(locks)}")
    for lk in locks:
        print("  " + store.lock_line(lk))
    return 0


def _mcp(args: argparse.Namespace) -> int:
    return mcp.serve(default_name=os.environ.get("ASF_HUB_SESSION"))


def register(sub: argparse._SubParsersAction) -> None:
    """The core commands: sessions, messages, statuses and locks."""
    c = command(sub, "join", "register or update a session: join --as NAME --tool claude [--project P] [--task T]",
                _join)
    c.add_argument("--tool", required=True, help=" | ".join(store.TOOLS))
    c.add_argument("--project", help="project the session works on")
    c.add_argument("--task", help='current task, e.g. "ABC-1 build"')
    c = command(sub, "post", 'send a message: post --as NAME [--to X|all] [--kind K] [--ref R] "text"', _post)
    c.add_argument("text", nargs="+")
    c.add_argument("--to", default=store.ALL, help="a session name or all (default)")
    c.add_argument("--project")
    c.add_argument("--kind", default="update", choices=store.KINDS)
    c.add_argument("--ref", help="ticket, document path or branch")
    c = command(sub, "read", "unread messages for the session (personal and broadcast), marked read; --all adds history",
                _read)
    c.add_argument("--all", action="store_true")
    c.add_argument("--project")
    command(sub, "who", "every session: online / away / lost (> 2 h), status, last seen", _who)
    c = command(sub, "sessions", "every session, or one: sessions [NAME]", _sessions)
    c.add_argument("name", nargs="?")
    c = command(sub, "status", 'status --as NAME [--state S] [--text "what I do"] sets yours; status [NAME] reads one',
                _status)
    c.add_argument("name", nargs="?", help="the session to read (default: yours, or every session)")
    c.add_argument("--state", choices=store.STATES)
    c.add_argument("--text", help="your status text")
    c = command(sub, "claim", "take a lock or extend your own: claim KEY --as NAME [--ttl 2h|30m] [--note N]", _claim)
    c.add_argument("key", help=store.KEY_EXAMPLES)
    c.add_argument("--ttl", help="30m, 2h (default), up to 7d")
    c.add_argument("--note")
    c = command(sub, "release", "release a lock: release KEY --as NAME [--force for another session's lock]", _release)
    c.add_argument("key")
    c.add_argument("--force", action="store_true")
    command(sub, "locks", "live locks", _locks)
    command(sub, "feed", "recent messages, sessions online and live locks (the default command)", _feed)
    help_ = "serve the hub tools over MCP on stdio; the session name comes from ASF_HUB_SESSION"
    sub.add_parser("mcp", help=help_, description=help_).set_defaults(handler=_mcp)


def build_parser() -> argparse.ArgumentParser:
    """The asf-hub parser with every module's commands registered."""
    parser = argparse.ArgumentParser(prog="asf-hub", description="Session hub shared by parallel agent sessions "
                                     "and their owner.")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--as", dest="as_", metavar="NAME", help="your session name (updates last seen)")
    parser.set_defaults(handler=_feed)
    sub = parser.add_subparsers(dest="action", metavar="COMMAND")
    register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Runs one command: 0 on success, 1 on an error, 3 when another session holds the lock."""
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except HubBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except HubError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except sqlite3.Error as exc:
        print(f"error: hub database {store.db_path()}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
