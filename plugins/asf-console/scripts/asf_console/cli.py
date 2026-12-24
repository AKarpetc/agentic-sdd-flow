"""The asf-console command line: run, install, uninstall and open."""
from __future__ import annotations

import argparse
import errno
import hmac
import http.client
import json
import os
import secrets
import sys
import webbrowser
from pathlib import Path

from . import ConsoleError, core, hosts, launchd
from .proof import proof

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
ADDRESS = "127.0.0.1"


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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if os.environ.get("ASF_HUB_WORKER"):
            raise ConsoleError("a worker does not use the console: it acts for the owner")
        args.run(args)
    except ConsoleError as exc:
        print(f"asf-console: {exc}", file=sys.stderr)
        return 1
    return 0
