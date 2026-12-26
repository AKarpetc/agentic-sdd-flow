"""Hub CLI for people and agents: feed, join, post, read, status, who, sessions, claim, release, locks, notes, mcp,
the orchestrator's dispatch, supervise, wait, runs, team, tell and stop, schedule, the local page ui and import.

Other hub modules add their commands through a `register(sub)` function called from `build_parser`."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from pathlib import Path

from . import (bot, brief, dispatch, effects, events, importer, mcp, memory, memory_cli, notes, orchestrator,
               permits, resources, schedule_cli, store, ui)
from .store import Hub, HubBusy, HubError, local_time

EXIT_ERROR, EXIT_BUSY, EXIT_NO_ROOM = 1, 3, 4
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
    m = hub.post(need_name(args, "post"), " ".join(args.text), args.to, args.project, args.kind, args.ref, args.mode)
    emit(args, m, [store.message_line(m)])
    return 0


@uses_hub
def _events(hub: Hub, args: argparse.Namespace) -> int:
    target = args.target
    if target.isdigit():
        target = dispatch.run_row(hub, int(target))["log"]
    rows = events.read(Path(target))
    if args.kinds:
        keep = {k.strip() for k in args.kinds.split(",")}
        rows = [e for e in rows if e["kind"] in keep]
    rows = rows[-args.limit:] if args.limit else rows
    emit(args, rows, [f"{local_time(e['at'], '%H:%M:%S') if e['at'] else '':8}  {e['kind']}  {e['text']}"
                      for e in rows], "no events")
    return 0


@uses_hub
def _effects(hub: Hub, args: argparse.Namespace) -> int:
    rows = effects.listing(hub, args.limit)
    label = {"started": "outcome unknown", "done": "done", "failed": "failed"}
    emit(args, rows, [f"{local_time(r['started_at'], '%H:%M')}  {label.get(r['state'], r['state'])}  {r['key']}  "
                      f"{r['session']}" + (f"  {r['result']}" if r["result"] else "") for r in rows],
         "no recorded side effects")
    return 0


@uses_hub
def _effect(hub: Hub, args: argparse.Namespace) -> int:
    row = effects.resolve(hub, args.key, args.outcome, need_name(args, "effect resolve"), args.result or "")
    emit(args, row or {}, [f"{args.key}: " + ("done" if row else "forgotten; the call may run again")])
    return 0


@uses_hub
def _receipt(hub: Hub, args: argparse.Namespace) -> int:
    rows = hub.receipt(args.id)
    emit(args, rows, [f"{r['session']} read it at {local_time(r['at']) if r['at'] else 'an unknown time'}"
                      for r in rows], f"nobody has read #{args.id}")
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
def _brief(hub: Hub, args: argparse.Namespace) -> int:
    data = brief.collect(hub)
    emit(args, data, brief.lines(data))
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
def _note(hub: Hub, args: argparse.Namespace) -> int:
    by = need_name(args, "note")
    if args.archive:
        if args.id is None:
            raise HubError("--archive needs --id")
        note = notes.archive(hub, by, args.id)
    else:
        fields = {"title": args.title, "text": " ".join(args.text) or None, "links": args.link,
                  "project": args.project, "ref": args.ref}
        note = notes.add(hub, by, **fields) if args.id is None else notes.update(hub, by, args.id, **fields)
    emit(args, note, [notes.line(note)])
    return 0


@uses_hub
def _notes(hub: Hub, args: argparse.Namespace) -> int:
    _touch(hub, args)
    words = " ".join(args.query)
    if words.isdigit():
        note = notes.get(hub, int(words))
        emit(args, note, [notes.whole(note)])
        return 0
    among = None if args.all or args.project == notes.EVERY else [args.project] if args.project else notes.names()
    rows = notes.find(hub, among, words, args.archived)
    emit(args, rows, notes.listing(rows), "no notes")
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


def _dispatch(args: argparse.Namespace) -> int:
    import asf_config

    orchestrator = need_name(args, "dispatch")
    root = Path(args.project_dir).expanduser().resolve() if args.project_dir else Path(asf_config.find_project_root())
    orch = asf_config.orchestration_config(asf_config.load_config(str(root)))
    p = dispatch.plan(orchestrator, args.tool, args.repo or dispatch.git_top_level(), args.key, args.brief, orch,
                      root, name=args.name, branch=args.branch, base=args.base, worktree_dir=args.worktree,
                      no_worktree=args.no_worktree, model=args.model)
    if args.dry_run:
        out = dispatch.preview(p)
        emit(args, out, dispatch.dry_run_lines(out))
        return 0
    hub = Hub()
    try:
        out = dispatch.dispatch(hub, p, ignore_resources=args.ignore_resources)
    finally:
        hub.close()
    emit(args, out, [dispatch.run_line({**out, "alive": True})])
    return 0


def _project_orchestration(project_dir: str | None) -> dict | None:
    import asf_config

    root = Path(project_dir).expanduser().resolve() if project_dir else Path(asf_config.find_project_root())
    return asf_config.orchestration_config(asf_config.load_config(str(root)))


@uses_hub
def _capacity(hub: Hub, args: argparse.Namespace) -> int:
    cap = dispatch.room(hub, resources.settings(_project_orchestration(args.project_dir)))
    off = "" if resources.enabled() else " (the gate is off: ASF_HUB_RESOURCES=off)"
    emit(args, {"slots": cap.slots, "byMemory": cap.by_memory, "byCpu": cap.by_cpu, "byLimit": cap.by_limit,
                "live": cap.live, "starting": cap.warming, "limit": cap.limit, "enabled": resources.enabled()},
         [f"workers that can start now: {cap.slots}{off}", cap.reason()])
    return 0


@uses_hub
def _supervise(hub: Hub, args: argparse.Namespace) -> int:
    orch = dispatch.orchestration_for(dispatch.run_row(hub, args.run_id))
    if resources.enabled():
        dispatch.lower_priority(resources.settings(orch))
    return 0 if dispatch.supervise(hub, args.run_id, orch=orch, guard=dispatch.start_guard) == 0 else EXIT_ERROR


@uses_hub
def _wait(hub: Hub, args: argparse.Namespace) -> int:
    name = need_name(args, "wait")
    kinds = tuple(k for k in (args.kinds or ",".join(dispatch.WAKE_KINDS)).split(",") if k)
    bad = [k for k in kinds if k not in store.KINDS]
    if bad:
        raise HubError(f'kind "{bad[0]}": one of {", ".join(store.KINDS)}')
    got = dispatch.wait(hub, name, store.parse_ttl(args.timeout), kinds=kinds)
    emit(args, got, [store.message_line(m) for m in got["messages"]], "nothing arrived in time")
    return 0


@uses_hub
def _runs(hub: Hub, args: argparse.Namespace) -> int:
    rows = dispatch.runs(hub, args.orchestrator, args.limit)
    emit(args, rows, [dispatch.run_line(r) for r in rows], "no runs")
    return 0


@uses_hub
def _team(hub: Hub, args: argparse.Namespace) -> int:
    rows = dispatch.team(hub, need_name(args, "team"))
    emit(args, rows, [dispatch.team_line(t) for t in rows], "no workers for this session")
    return 0


@uses_hub
def _tell(hub: Hub, args: argparse.Namespace) -> int:
    out = dispatch.tell(hub, args.worker, need_name(args, "tell"), " ".join(args.text), now=args.now,
                        ignore_resources=args.ignore_resources)
    line = (f"{args.worker}: request #{out['message']['id']} posted ({out['message']['mode']})" if out["how"] == "message"
            else f"{args.worker}: resuming its conversation — " + dispatch.run_line({**out["run"], "alive": True}))
    emit(args, out, [line])
    return 0


@uses_hub
def _permits(hub: Hub, args: argparse.Namespace) -> int:
    dispatch.close_orphan_permits(hub)
    rows = permits.pending(hub, [args.project] if args.project else None)
    emit(args, rows, [f"{permits.line(p)} — since {local_time(p['asked_at'], '%H:%M')}" for p in rows],
         "no open permission requests")
    return 0


@uses_hub
def _permit(hub: Hub, args: argparse.Namespace) -> int:
    p = permits.decide(hub, args.id, args.decision == "allow", need_name(args, "permit"))
    emit(args, p, [f"#{p['id']} {p['state']}: {p['worker']} {p['title']}"])
    return 0


@uses_hub
def _stop(hub: Hub, args: argparse.Namespace) -> int:
    r = dispatch.stop(hub, args.worker, need_name(args, "stop"), args.force)
    emit(args, r, [f"stopped: {r['name']} (pid {r['pid']})"])
    return 0


def register_dispatch(sub: argparse._SubParsersAction) -> None:
    """The orchestrator's commands: launch, supervise, wait for, list, steer and stop workers."""
    c = command(sub, "dispatch", "launch a worker: dispatch --as ORCH --tool claude|antigravity --key KEY --brief FILE "
                "[--repo DIR] [--project-dir DIR] [--name N] [--branch B] [--base REF] [--worktree DIR | --no-worktree] [--model M] "
                "[--dry-run] [--ignore-resources]", _dispatch)
    c.add_argument("--tool", required=True, choices=dispatch.TOOLS)
    c.add_argument("--repo", help="the repository to work in (default: the current git top-level)")
    c.add_argument("--project-dir",
                   help="the project whose config and plans folder to use (default: found from here)")
    c.add_argument("--key", required=True, help="task key, e.g. ABC-123")
    c.add_argument("--brief", required=True, help="the task brief the worker reads first")
    c.add_argument("--name", help="worker session name (default: <project>-<key>-<tool>)")
    c.add_argument("--branch", help="worktree branch (default: branchPattern from the config)")
    c.add_argument("--base", default="HEAD", help="start point of a new branch (default: HEAD)")
    c.add_argument("--worktree", help="worktree folder (default: <worktreeRoot or repo parent>/<repo>-<key>)")
    c.add_argument("--no-worktree", action="store_true", help="work in the repository itself")
    c.add_argument("--model", help="model for the worker (default: from the config)")
    c.add_argument("--dry-run", action="store_true", help="print the plan, command and prompt; start nothing")
    c.add_argument("--ignore-resources", action="store_true",
                   help="start even when the machine has no room for another worker (see capacity)")
    c = command(sub, "capacity", "how many workers fit on this machine now: capacity [--project-dir DIR]", _capacity)
    c.add_argument("--project-dir", help="the project whose orchestration.resources to use (default: found from here)")
    c = command(sub, "supervise", "run one dispatched worker to its exit (started by dispatch)", _supervise)
    c.add_argument("run_id", type=int)
    c = command(sub, "wait", "wait for personal questions, requests, done, alerts and events: wait --as NAME "
                "[--timeout 30m] [--kinds question,done]", _wait)
    c.add_argument("--timeout", default="30m")
    c.add_argument("--kinds", help="comma-separated message kinds that wake (default: all but update)")
    c = command(sub, "runs", "recent worker runs: runs [--orchestrator NAME]", _runs)
    c.add_argument("--orchestrator")
    c.add_argument("--limit", type=int, default=50)
    command(sub, "team", "your workers: latest run, hub state and last step (team --as ORCH)", _team)
    c = command(sub, "tell", 'instruct a worker: tell WORKER --as ORCH [--now] "text"', _tell)
    c.add_argument("worker")
    c.add_argument("text", nargs="+")
    c.add_argument("--now", action="store_true", help="end the running worker's turn with it (human senders only)")
    c.add_argument("--ignore-resources", action="store_true",
                   help="resume a finished worker even when the machine has no room for it")
    c = command(sub, "permits", "open permission requests of workers: permits [--project P]", _permits)
    c.add_argument("--project")
    c = command(sub, "permit", "answer a worker's permission request: permit ID allow|deny --as NAME", _permit)
    c.add_argument("id", type=int)
    c.add_argument("decision", choices=("allow", "deny"))
    c = command(sub, "stop", "stop a worker's process: stop WORKER --as NAME [--force]", _stop)
    c.add_argument("worker")
    c.add_argument("--force", action="store_true", help="stop a worker another session launched")


def _ui(args: argparse.Namespace) -> int:
    return ui.serve(args.port, args.token or secrets.token_urlsafe(16), args.project)


CORE_ROOT = Path(__file__).resolve().parents[2]


def _bot(args: argparse.Namespace) -> int:
    if args.action == "install":
        path = Path.home() / "Library" / "LaunchAgents" / f"{bot.launch_agent_label(args.name)}.plist"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(bot.launch_agent_plist(CORE_ROOT, args.name), encoding="utf-8")
        print(f"wrote {path}\nstart it: launchctl bootstrap gui/$(id -u) {path}")
        return 0
    try:
        settings = bot.load_settings(name=args.name, require_chat=args.action != "chats")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if args.action == "chats":
        for update in bot.TelegramApi(settings.token)("getUpdates", {"timeout": 0}) or []:
            chat = (update.get("message") or {}).get("chat") or {}
            print(f"{chat.get('id')}  {chat.get('username') or chat.get('title') or ''}")
        return 0
    def log(line: str) -> None:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}", file=sys.stderr, flush=True)

    hub = Hub()
    try:
        b = bot.Bot(hub, settings, log=log, launcher=lambda: orchestrator.launch(hub, CORE_ROOT, name=settings.orchestrator,
                                                                       root=settings.root))
        if args.action == "once":
            print(f"handled {b.poll_once(timeout=0)} updates")
            return 0
        bot.run_forever(b, log)
        return 0
    finally:
        hub.close()


def register_bot(sub: argparse._SubParsersAction) -> None:
    help_ = ("the Telegram bot without a model: bot run (poll forever), bot once, bot chats (find your chat id), "
             "bot install (a launchd agent); settings in ~/.agentic-sdd-flow/.env")
    c = sub.add_parser("bot", help=help_, description=help_)
    c.add_argument("action", choices=("run", "once", "chats", "install"))
    c.add_argument("--name", default="default",
                   help="a project bot: settings in ~/.agentic-sdd-flow/bots/<name>.env (default: ~/.agentic-sdd-flow/.env)")
    c.set_defaults(handler=_bot)


def register_ui(sub: argparse._SubParsersAction) -> None:
    """The local page: sessions, runs, locks, the feed and a form to message sessions."""
    c = command(sub, "ui", "serve the hub page on 127.0.0.1 until Ctrl-C: ui [--port 8765] [--project P]", _ui)
    c.add_argument("--port", type=int, default=8765)
    c.add_argument("--project", help="open the feed filtered to this project")
    c.add_argument("--token", help="the page token (default: a new random one per run)")


@uses_hub
def _import(hub: Hub, args: argparse.Namespace) -> int:
    counts = importer.import_db(hub, Path(args.path), args.dry_run)
    emit(args, counts, [f"{t}: added {c['added']}, skipped {c['skipped']}" for t, c in counts.items()])
    return 0


def register_import(sub: argparse._SubParsersAction) -> None:
    """Copying sessions, messages, reads, locks and runs from another hub database."""
    c = command(sub, "import", "copy sessions, messages, reads, locks and runs from another hub database: "
                "import PATH [--dry-run]", _import)
    c.add_argument("path", help="the other hub database, opened read-only")
    c.add_argument("--dry-run", action="store_true", help="print the counts; write nothing")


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
    c.add_argument("--mode", default="queue", choices=store.MODES,
                   help="when a running recipient gets it: queue (turn's edge), steer (next tool call), "
                        "interrupt (ends its turn; human senders only)")
    c = command(sub, "events", "a worker's events from its log or a transcript: events RUN_ID|PATH", _events)
    c.add_argument("target", help="a run id from asf-hub runs, or the path of a log or Claude Code transcript")
    c.add_argument("--kinds", help="comma-separated: prompt,message,command,edit,read,tool,subagent,permission,usage,result")
    c.add_argument("--limit", type=int, default=0, help="only the last N events")
    c = command(sub, "effects", "side effects of workers (MRs, comments, other writes) and how they ended", _effects)
    c.add_argument("--limit", type=int, default=50)
    c = command(sub, "effect", "after checking the target: effect resolve KEY done|absent [--result R] --as NAME",
                _effect)
    c.add_argument("action", choices=("resolve",))
    c.add_argument("key")
    c.add_argument("outcome", choices=("done", "absent"))
    c.add_argument("--result", help="the link or id of what exists")
    c = command(sub, "receipt", "who has read a message and when: receipt MESSAGE_ID", _receipt)
    c.add_argument("id", type=int)
    c = command(sub, "read", "unread messages for the session (personal and broadcast), marked read; --all adds history",
                _read)
    c.add_argument("--all", action="store_true")
    c.add_argument("--project")
    command(sub, "who", "every session: online / away / lost (> 2 h), status, last seen", _who)
    command(sub, "brief", "a few lines: who needs you and why, who works or went silent, failed runs, locks", _brief)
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
    c = command(sub, "note", "leave a note for later sessions and the owner: note --as NAME --title T [--link L]... "
                '[--project P] [--ref R] "text"; --id ID changes one, --id ID --archive takes it out of the lists', _note)
    c.add_argument("text", nargs="*")
    c.add_argument("--title", help="what it is about, in one line")
    c.add_argument("--link", action="append", help="a file or a web address; again for each one")
    c.add_argument("--project", help="the project it is about (default: the project of this folder)")
    c.add_argument("--ref", help="ticket or branch")
    c.add_argument("--id", type=int, help="change this note; what is left out stays")
    c.add_argument("--archive", action="store_true", help="with --id: the note no longer holds")
    c = command(sub, "notes", "the project's notes, the latest first: notes [WORDS | ID] [--project P | --all]", _notes)
    c.add_argument("query", nargs="*", help="words that all stand in the note, or one note's id for its whole text")
    c.add_argument("--project", help="a project's notes (default: those of the project of this folder)")
    c.add_argument("--all", action="store_true", help="notes of every project")
    c.add_argument("--archived", action="store_true", help="archived ones too")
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
    register_dispatch(sub)
    register_ui(sub)
    register_import(sub)
    register_bot(sub)
    memory_cli.register(sub, command, emit)
    schedule_cli.register(sub, command, emit)
    return parser


def _check_identity(args: argparse.Namespace) -> None:
    """A hub session (ASF_HUB_SESSION) acts only under its own name and never as a human."""
    session = os.environ.get("ASF_HUB_SESSION")
    if not session:
        return
    as_ = getattr(args, "as_", None)
    if as_ and as_ != session:
        raise HubError(f'this shell belongs to hub session "{session}": use --as {session}, not --as {as_}')
    if getattr(args, "tool", None) == "human":
        raise HubError('an agent session joins with its own tool, not "human"')


def main(argv: list[str] | None = None) -> int:
    """Runs one command: 0 on success, 1 on an error, 3 when another session holds the lock, 4 when no worker
    fits on the machine."""
    args = build_parser().parse_args(argv)
    try:
        _check_identity(args)
        return args.handler(args)
    except HubBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except resources.NoRoom as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_NO_ROOM
    except (HubError, memory.MemoryStoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except sqlite3.Error as exc:
        name, path = ("memory", memory.memory_dir() / "memory.db") if args.action == "memory" else \
            ("hub", store.db_path())
        print(f"error: {name} database {path}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
