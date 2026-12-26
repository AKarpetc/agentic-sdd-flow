"""The page's HTTP server: static files for anyone on this machine, the API for the holder of the token.

It listens on 127.0.0.1 only. The token travels in the Authorization header, not in a cookie: a browser sends the
cookies of 127.0.0.1 to every local port."""
from __future__ import annotations

import hmac
import http.server
import json
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from asf_hub import redact
from asf_hub.resources import NoRoom
from asf_hub.store import OWNER, HubError

from .fleet import Fleet, NoMachine, build
from .hosts import Config, console_dir
from .proof import proof
from .store import Store

ADDRESS = "127.0.0.1"
MAX_BODY = 256 * 1024
SOCKET_TIMEOUT = 30
REFRESH_SECONDS = 3.0
FILES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         **{f"/{name}": (name, "text/javascript") for name in ("app.mjs", "dom.mjs", "logic.mjs", "strings.mjs")}}
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                      "img-src data:; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"}


class _Refused(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def _error(exc: Exception) -> dict:
    return {"error": redact.scrub(str(exc)) or type(exc).__name__}


def _field(body: dict, name: str, kind: type, default: Any = ...) -> Any:
    value = body.get(name, default)
    if value is ...:
        raise _Refused(400, f"{name} is missing")
    if value is not default and (not isinstance(value, kind) or (kind is int and isinstance(value, bool))):
        raise _Refused(400, f"{name} must be {kind.__name__}")
    return value


def _whose(body: dict) -> dict:
    return {"host": _field(body, "host", str, None), "worker": _field(body, "worker", str)}


def _by(body: dict) -> str:
    return _field(body, "as", str, OWNER)


def _tell(fleet: Fleet, body: dict) -> dict:
    return fleet.tell(**_whose(body), text=_field(body, "text", str), now=_field(body, "now", bool, False), by=_by(body))


def _stop(fleet: Fleet, body: dict) -> dict:
    return fleet.stop(**_whose(body), by=_by(body))


def _permit(fleet: Fleet, body: dict) -> dict:
    return fleet.permit(_field(body, "host", str), _field(body, "id", int), _field(body, "allow", bool))


def _collect(fleet: Fleet, body: dict) -> dict:
    return fleet.collect(**_whose(body))


def _unlock(fleet: Fleet, body: dict) -> dict:
    return fleet.unlock(**_whose(body))


def _dispatch(fleet: Fleet, body: dict) -> dict:
    return fleet.dispatch(*(_field(body, name, str) for name in ("host", "project", "key", "brief", "tool")),
                          model=_field(body, "model", str, None), by=_by(body), base=_field(body, "base", str, None),
                          reuse=_field(body, "reuse", bool, False))


ACTIONS: dict[str, Callable[[Fleet, dict], dict]] = {
    "/api/tell": _tell, "/api/stop": _stop, "/api/permit": _permit, "/api/dispatch": _dispatch,
    "/api/collect": _collect, "/api/unlock": _unlock}


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, token: str, fleet: Fleet, page_dir: Path):
        super().__init__((ADDRESS, port), Handler)
        self.token, self.fleet, self.page_dir = token, fleet, page_dir
        self.names = {f"{name}:{self.server_address[1]}" for name in (ADDRESS, "localhost")}


class Handler(http.server.BaseHTTPRequestHandler):
    server: Server
    timeout = SOCKET_TIMEOUT

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def log_message(self, format: str, *args: object) -> None:
        """Requests are not logged: the page asks every few seconds."""

    def _answer(self, route: Callable[[], dict | None]) -> None:
        try:
            self._check_site()
            body = route()
            if body is not None:
                self._json(200, body)
        except _Refused as exc:
            self._json(exc.status, _error(exc))
        except NoMachine as exc:
            self._json(404, _error(exc))
        except NoRoom as exc:
            self._json(409, _error(exc))
        except HubError as exc:
            self._json(400, _error(exc))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as exc:  # the page shows the reason, the service log keeps the traceback
            traceback.print_exc(file=sys.stderr)
            self._json(500, _error(exc))

    def _check_site(self) -> None:
        """Refuses a page of another site and a foreign name that resolves to this machine."""
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in self.server.names or (
                origin is not None and origin not in {f"http://{name}" for name in self.server.names}):
            raise _Refused(403, "only the console's own page may ask")

    def _check_token(self) -> None:
        given = (self.headers.get("Authorization") or "").encode("latin-1", "replace")
        if not hmac.compare_digest(given, f"Bearer {self.server.token}".encode()):
            raise _Refused(403, "open the page again with asf-console open")

    def _get(self) -> dict | None:
        url = urlsplit(self.path)
        if url.path in FILES:
            name, kind = FILES[url.path]
            self._send(200, kind, (self.server.page_dir / name).read_bytes())
            return None
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        if url.path == "/api/proof":
            if not query.get("nonce"):
                raise _Refused(400, "nonce is missing")
            return {"proof": proof(self.server.token, query["nonce"])}
        self._check_token()
        if url.path == "/api/state":
            return self.server.fleet.state(all_finished=query.get("finished") == "all")
        if url.path == "/api/notes":
            return self.server.fleet.notes()
        if url.path == "/api/transcript":
            start = query.get("start")
            if start is not None and not start.isdecimal():
                raise _Refused(400, "start must be a number")
            return self.server.fleet.transcript(query.get("host", ""), query.get("worker", ""),
                                                start=int(start) if start else None, version=query.get("version"))
        raise _Refused(404, "no such address")

    def _post(self) -> dict:
        self._check_token()
        action = ACTIONS.get(self.path)
        if action is None:
            raise _Refused(404, "no such address")
        body = self._body()
        host = body.get("host")
        try:
            answer = action(self.server.fleet, body)
            host = answer.get("host", host)
        finally:
            self._refresh(host)
        return answer

    def _refresh(self, host: object) -> None:
        """The next state shows what the action did; a machine that cannot be reached is not waited for."""
        poller = self.server.fleet.pollers.get(host) if isinstance(host, str) else None
        if poller is not None:
            poller.refresh_within(REFRESH_SECONDS)

    def _body(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise _Refused(415, "send application/json")
        length = self.headers.get("Content-Length") or ""
        if not length.isdecimal():
            raise _Refused(411, "Content-Length is missing")
        if int(length) > MAX_BODY:
            raise _Refused(413, f"more than {MAX_BODY // 1024} KB")
        try:
            body = json.loads(self.rfile.read(int(length)))
        except ValueError:
            raise _Refused(400, "the body is not JSON") from None
        if not isinstance(body, dict):
            raise _Refused(400, "the body must be a JSON object")
        return body

    def _json(self, status: int, body: dict) -> None:
        self._send(status, "application/json", json.dumps(body).encode())

    def _send(self, status: int, kind: str, data: bytes) -> None:
        try:
            self.send_response(status)
            for name, value in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(data)),
                                **HEADERS}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True


def make_server(port: int, token: str, fleet: Fleet, page_dir: Path) -> Server:
    """The bound server over the machines of `fleet`. Port 0 takes a free one."""
    return Server(port, token, fleet, page_dir)


def start(config: Config, token: str, page_dir: Path) -> Server:
    """The bound server over this machine's hub and the machines of `hosts.json`; the caller runs it."""
    os.environ.pop("CLAUDE_PROJECT_DIR", None)  # the project of a worker follows from its folder, not the caller's
    fleet = build(config, Store(console_dir() / "console.db"))
    server = make_server(config.port, token, fleet, page_dir)
    fleet.start()
    return server
