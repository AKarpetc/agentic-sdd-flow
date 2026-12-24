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
from asf_hub.store import HubError

from .hosts import Config
from .local import LocalHost
from .poller import Poller
from .proof import proof

ADDRESS = "127.0.0.1"
MAX_BODY = 256 * 1024
SOCKET_TIMEOUT = 30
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


def _tell(host: Any, body: dict) -> dict:
    return host.tell(_field(body, "worker", str), _field(body, "text", str), now=_field(body, "now", bool, False))


def _stop(host: Any, body: dict) -> dict:
    return host.stop(_field(body, "worker", str))


def _permit(host: Any, body: dict) -> dict:
    return host.permit(_field(body, "id", int), _field(body, "allow", bool))


def _dispatch(host: Any, body: dict) -> dict:
    return host.dispatch(*(_field(body, name, str) for name in ("project", "key", "brief", "tool")),
                         model=_field(body, "model", str, None))


ACTIONS: dict[str, Callable[[Any, dict], dict]] = {
    "/api/tell": _tell, "/api/stop": _stop, "/api/permit": _permit, "/api/dispatch": _dispatch}


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, token: str, hosts: dict[str, Poller], page_dir: Path):
        super().__init__((ADDRESS, port), Handler)
        self.token, self.hosts, self.page_dir = token, hosts, page_dir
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
            states = [p.state(all_finished=query.get("finished") == "all") for p in self.server.hosts.values()]
            return {"hosts": [s["host"] for s in states], "workers": [w for s in states for w in s["workers"]],
                    "hidden": sum(s["hidden"] for s in states)}
        if url.path == "/api/transcript":
            start = query.get("start")
            if start is not None and not start.isdecimal():
                raise _Refused(400, "start must be a number")
            return self._host(query.get("host")).host.transcript(
                query.get("worker", ""), start=int(start) if start else None, version=query.get("version"))
        raise _Refused(404, "no such address")

    def _post(self) -> dict:
        self._check_token()
        action = ACTIONS.get(self.path)
        if action is None:
            raise _Refused(404, "no such address")
        body = self._body()
        poller = self._host(body.get("host"))
        try:
            return action(poller.host, body)
        finally:
            poller.refresh()

    def _host(self, name: object) -> Poller:
        poller = self.server.hosts.get(name) if isinstance(name, str) else None
        if poller is None:
            raise _Refused(404, f"no machine {name}")
        return poller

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
        self._send(status, "application/json", json.dumps(body, ensure_ascii=False).encode())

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


def make_server(port: int, token: str, hosts: dict[str, Poller], page_dir: Path) -> Server:
    """The bound server; `hosts` maps a machine name to its poller. Port 0 takes a free one."""
    return Server(port, token, hosts, page_dir)


def start(config: Config, token: str, page_dir: Path) -> Server:
    """The bound server over this machine's hub; the caller runs it."""
    os.environ.pop("CLAUDE_PROJECT_DIR", None)  # the project of a worker follows from its folder, not the caller's
    local = config.local
    return make_server(config.port, token, {local.name: Poller(local.name, LocalHost(local))}, page_dir)
