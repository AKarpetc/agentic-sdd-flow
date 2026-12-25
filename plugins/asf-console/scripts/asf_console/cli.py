"""The asf-console command line: run, install, uninstall and open."""
from __future__ import annotations

import argparse
import errno
import hmac
import http.client
import io
import json
import os
import secrets
import sys
import webbrowser
from collections.abc import Callable
from pathlib import Path

from . import ConsoleError, core, hosts, launchd
from .proof import proof

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
ADDRESS = "127.0.0.1"
ANSWER_SECONDS = 700  # fetching a big branch


def token() -> str:
    """The page's permanent token, made on first use in a file only this user reads."""
    path = hosts.console_dir() / "token"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        value = path.read_text(encoding="utf-8").strip()
        if not value:
            raise ConsoleError(f"{path} is empty: delete it and run asf-console install") from None
        return value
    value = secrets.token_urlsafe(32)
    with open(handle, "w", encoding="utf-8") as out:
        out.write(value + "\n")
    return value


def _run(_: argparse.Namespace) -> None:
    config = hosts.load()
    core.load(PLUGIN_ROOT)
    from . import service  # needs the core on the import path

    try:
        server = service.start(config, token(), PLUGIN_ROOT / "page")
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        raise ConsoleError(f"port {config.port} is busy: the console already runs, or set another port in "
                           f"{hosts.console_dir() / 'hosts.json'}") from exc
    print(f"asf-console listens on http://{ADDRESS}:{config.port}; open it with asf-console open", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass  # Ctrl-C is how a service in a terminal ends


def _install(_: argparse.Namespace) -> None:
    core.load(PLUGIN_ROOT)
    path = hosts.write_default()
    hosts.load()
    token()
    print(f"started {launchd.install(PLUGIN_ROOT)}\nopen the page: asf-console open\n"
          f"projects to launch workers in: {path}; run asf-console install again after a change")


def _uninstall(_: argparse.Namespace) -> None:
    print(f"stopped and removed {launchd.uninstall()}; settings stay in {hosts.console_dir()}")


def _version() -> str:
    return json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]


def _agent(_: argparse.Namespace) -> None:
    versions = {"core": core.load(PLUGIN_ROOT), "console": _version()}
    from . import agent  # needs the core on the import path

    agent.run(versions, hosts.console_dir() / "agent.db")


def _is_console(port: int, secret: str) -> bool:
    """Whether the program on the port has this console's token; it is asked without being told the token."""
    nonce = secrets.token_urlsafe(16)
    conn = http.client.HTTPConnection(ADDRESS, port, timeout=2)
    try:
        conn.request("GET", f"/api/proof?nonce={nonce}")
        given = json.loads(conn.getresponse().read(1000))["proof"]
    except (http.client.HTTPException, ValueError, KeyError, TypeError, TimeoutError):
        return False
    finally:
        conn.close()
    return isinstance(given, str) and hmac.compare_digest(given.encode(), proof(secret, nonce).encode())


def _open(args: argparse.Namespace) -> None:
    port, secret = hosts.load().port, token()
    try:
        ours = _is_console(port, secret)
    except OSError:
        raise ConsoleError(f"nothing listens on port {port}: start the console with asf-console install, "
                           "or asf-console run in a terminal") from None
    if not ours:
        raise ConsoleError(f"the program on port {port} is not this console: free the port, or set another one in "
                           "hosts.json, and run asf-console install again")
    url = f"http://{ADDRESS}:{port}/#token={secret}"
    if args.print:
        print(url)
    elif not webbrowser.open(url):
        raise ConsoleError("no browser to open: asf-console open --print shows the address")


def _ask(path: str, body: dict | None = None) -> dict:
    """One question to the running service; its refusal becomes the command's error."""
    port, secret = hosts.load().port, token()
    try:
        if not _is_console(port, secret):
            raise ConsoleError(f"the program on port {port} is not this console")
        conn = http.client.HTTPConnection(ADDRESS, port, timeout=ANSWER_SECONDS)
        try:
            conn.request("POST" if body is not None else "GET", path,
                         body=json.dumps(body) if body is not None else None,
                         headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"})
            response = conn.getresponse()
            answer = json.loads(response.read())
        finally:
            conn.close()
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise ConsoleError(f"the console service on port {port} does not answer ({exc}): start it with "
                           "asf-console install, or asf-console run in a terminal") from exc
    if response.status != 200:
        raise ConsoleError(answer.get("error") or f"status {response.status}")
    return answer


def _by(args: argparse.Namespace) -> str:
    """The name to act under: a hub session acts only as itself."""
    session = os.environ.get("ASF_HUB_SESSION")
    if session and args.as_ != session:
        raise ConsoleError(f'this shell belongs to hub session "{session}": use --as {session}, not --as {args.as_}')
    return args.as_


def _show(args: argparse.Namespace, answer: dict, text: str) -> None:
    print(json.dumps(answer, ensure_ascii=False) if args.json else text)


def _dispatch(args: argparse.Namespace) -> None:
    try:
        brief = Path(args.brief).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConsoleError(f"no brief: {exc}") from exc
    body = {"as": _by(args), "host": args.host, "project": args.project, "key": args.key, "brief": brief,
            "tool": args.tool, "reuse": args.reuse}
    body.update({name: value for name, value in (("model", args.model), ("base", args.base)) if value})
    out = _ask("/api/dispatch", body)
    _show(args, out, f"launched {out['name']} on {out['host']}")


def _tell(args: argparse.Namespace) -> None:
    out = _ask("/api/tell", {"as": _by(args), "worker": args.worker, "text": " ".join(args.text), "now": args.now})
    _show(args, out, f"{args.worker} goes on with it" if out["how"] == "resume" else
          f"{args.worker} reads it at its next tool call")


def _stop(args: argparse.Namespace) -> None:
    out = _ask("/api/stop", {"as": _by(args), "worker": args.worker})
    _show(args, out, f"stopped {args.worker}")


def _collect(args: argparse.Namespace) -> None:
    out = _ask("/api/collect", {"worker": args.worker})
    if out["error"]:
        raise ConsoleError(f"the branch is still there: {out['error']}")
    parts = [f"{out['ref']}, {out['commits']} commits" if out["ref"] else "no commits"]
    parts += [f"report {out['report']}"] if out["report"] else []
    parts += [f"{out['dirty']} uncommitted files stay there"] if out["dirty"] else []
    _show(args, out, "; ".join(parts))


def _team(args: argparse.Namespace) -> None:
    out = _ask("/api/state" + ("?finished=all" if args.all else ""))
    lines = []
    for host in out["hosts"]:
        facts = f"{host['live']} working, room for {host['slots']} more" if host["online"] else \
            "connecting" if host["online"] is None else f"no connection since {host['since']}: {host['error']}"
        lines.append(f"{host['name']}: {facts}")
    lines += [f"{w.get('home_name') or w['name']} ({w['host']}) {w['card']} - {w['state']}: {w['text']}" for w in out["workers"]]
    _show(args, out, "\n".join(lines))


def _check_hosts(args: argparse.Namespace) -> None:
    """Asks every machine itself, without the service, what keeps it from taking workers."""
    config = hosts.load()
    versions = {"core": core.load(PLUGIN_ROOT), "console": _version()}
    from . import checkup  # needs the core on the import path

    found = checkup.run(config, versions)
    _show(args, found, "\n".join(f"{name}: {'; '.join(lines) if lines else 'ready'}" for name, lines in found.items()))
    if any(found.values()):
        raise ConsoleError("some machines are not ready")


def _projects(args: argparse.Namespace) -> None:
    config = hosts.load()
    table = {project: list(config.machines_of(project)) for project in config.known}
    lines = [f"{project}: {', '.join(names) or 'nowhere'}" for project, names in table.items()]
    lines += [f"{project}: no such project, its rule holds for nobody" for project in config.strangers]
    _show(args, table, "\n".join(lines))


def _place(args: argparse.Namespace) -> None:
    hosts.place(args.project, args.machines)
    _projects(args)
    if not launchd.restart():
        print("restart asf-console run: it reads hosts.json when it starts", file=sys.stderr)


def _clone(args: argparse.Namespace) -> None:
    config = hosts.load()
    core.load(PLUGIN_ROOT)
    from . import checkup, clones  # needs the core on the import path

    repo = config.local.projects.get(args.project)
    if repo is None:
        raise ConsoleError(f'no project "{args.project}" on {config.home}')
    url = clones.public(clones.origin(repo))
    if not url:
        raise ConsoleError(f"{repo} has no origin to clone from")
    out = checkup.clone(config, args.host, args.project, url)
    _show(args, out, f"cloned {args.project} into {out['folder']} on {args.host}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="asf-console", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="serve the page in this terminal").set_defaults(run=_run)
    commands.add_parser("install", help="start the service with every login (macOS), or restart it"
                        ).set_defaults(run=_install)
    commands.add_parser("uninstall", help="stop the service").set_defaults(run=_uninstall)
    c = commands.add_parser("open", help="open the page in the browser")
    c.add_argument("--print", action="store_true", help="print the address, which carries the token, instead")
    c.set_defaults(run=_open)
    commands.add_parser("agent", help="answer the console of another computer over stdin and stdout"
                        ).set_defaults(run=_agent)
    _add_worker_commands(commands)
    return parser


def _add_worker_commands(commands: argparse._SubParsersAction) -> None:
    """Commands an orchestrator uses; they go through the running service."""
    def add(name: str, run: Callable[[argparse.Namespace], None], text: str, acts: bool = True) -> argparse.ArgumentParser:
        c = commands.add_parser(name, help=text)
        c.add_argument("--json", action="store_true", help="print the whole answer")
        if acts:
            c.add_argument("--as", dest="as_", required=True, metavar="NAME", help="your hub session")
        c.set_defaults(run=run)
        return c

    c = add("dispatch", _dispatch, "launch a worker on one of the machines")
    c.add_argument("--host", default="auto", help="a machine of hosts.json, or auto: where most workers still fit")
    c.add_argument("--tool", default="claude", choices=hosts.TOOLS)
    c.add_argument("--project", required=True, help="the project's name in hosts.json")
    c.add_argument("--key", required=True, help="the ticket, e.g. ABC-123")
    c.add_argument("--brief", required=True, metavar="FILE")
    c.add_argument("--model")
    c.add_argument("--base", help="what the branch starts from (default: HEAD of this machine's clone)")
    c.add_argument("--reuse", action="store_true", help="go on in a branch and folder that are already on that machine")
    c = add("tell", _tell, "write to a worker on any machine; a finished one goes on")
    c.add_argument("worker")
    c.add_argument("text", nargs="+")
    c.add_argument("--now", action="store_true", help="interrupt its current step (owner only)")
    add("stop", _stop, "stop a worker on any machine").add_argument("worker")
    add("collect", _collect, "fetch a worker's branch and report from its machine", acts=False).add_argument("worker")
    add("team", _team, "the machines and their workers", acts=False).add_argument("--all", action="store_true",
                                                                                   help="older workers too")
    c = add("projects", _projects, "which machines each project may run on", acts=False)
    more = c.add_subparsers(dest="what")
    p = more.add_parser("place", help="let a project, or * for all the others, run on these machines")
    p.add_argument("project")
    p.add_argument("machines", nargs="+", metavar="MACHINE", help='names from hosts.json, or "all"')
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p.set_defaults(run=_place)
    p = more.add_parser("clone", help="clone a project onto a machine it may run on")
    p.add_argument("project")
    p.add_argument("--host", required=True)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p.set_defaults(run=_clone)
    c = commands.add_parser("hosts", help="the machines of hosts.json").add_subparsers(dest="what", required=True)
    c = c.add_parser("check", help="what keeps each machine from taking workers")
    c.add_argument("--json", action="store_true")
    c.set_defaults(run=_check_hosts)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")  # half an emoji of a worker's text
    try:
        if os.environ.get("ASF_HUB_WORKER"):
            raise ConsoleError("a worker does not use the console: it acts for the owner")
        args.run(args)
    except ConsoleError as exc:
        print(f"asf-console: {exc}", file=sys.stderr)
        return 1
    return 0
