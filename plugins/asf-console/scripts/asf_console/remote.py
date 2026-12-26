"""Another computer: the methods of `LocalHost`, asked over a connection that is made again when it breaks."""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from asf_hub.store import HubError

from .agent import PROTOCOL, WRITES
from .hosts import HostConfig
from .link import Disconnected, Link

HELLO_TIMEOUT = 40  # a sleeping WSL starts first
READ_TIMEOUT = 15
CHECK_TIMEOUT = 150  # it may have to fetch the commit first
WRITE_TIMEOUT = 175
BUNDLE_TIMEOUT = 600
RETRY_SECONDS = 40
PAUSES = (5, 10, 20, 40, 60)
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
               "-o", "ServerAliveCountMax=3")
START = """c="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins"
for a in "$c/marketplaces/agentic-sdd-flow/plugins/asf-console" \
$(ls -d "$c"/cache/agentic-sdd-flow/asf-console/* 2>/dev/null | sort -rV); do
[ -f "$a/scripts/asf-console.py" ] && exec python3 "$a/scripts/asf-console.py" agent; done
echo "asf-console is not installed there" >&2; exit 1"""


def command(config: HostConfig) -> list[str]:
    """The ssh command with a login shell that reads its script from stdin, so no quotes cross the shells between."""
    ssh = [os.path.expanduser(part) if part.startswith("~/") else part for part in config.ssh]
    options = SSH_OPTIONS if Path(ssh[0]).name == "ssh" else ()
    return [ssh[0], *options, *ssh[1:], f"{config.shell} bash -ls".strip()]


def script(config: HostConfig) -> str:
    return f"exec {config.agent} agent" if config.agent else START


class RemoteHost:
    """Calls the agent of one computer. A broken connection is made again after a growing pause; an action of the
    owner does not wait for the pause and is repeated under its own number, so it is done once."""

    def __init__(self, config: HostConfig, connect: Callable[[HostConfig], Link] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.config = config
        self.versions: dict = {}
        self._connect = connect or (lambda c: Link(c.name, command(c), script(c)))
        self._sleep, self._clock = sleep, clock
        self._link: Link | None = None
        self._lock = threading.Lock()
        self._failures = 0
        self._next_try = float("-inf")
        self._error = ""

    def __getattr__(self, method: str) -> Callable[..., Any]:
        """`state`, `transcript`, `notes`, `check`, `doctor`, `sync`, `tell`, `stop`, `dispatch` and `post` go to the agent."""
        if method not in (*WRITES, "state", "transcript", "notes", "check", "doctor", "sync"):
            raise AttributeError(method)
        return lambda **params: self.call(method, **params)

    def call(self, method: str, request: str | None = None, **params: Any) -> Any:
        """One request; an action (`WRITES`) is repeated while the connection breaks, under the same number."""
        write = method in WRITES
        timeout = WRITE_TIMEOUT if write else CHECK_TIMEOUT if method == "check" else READ_TIMEOUT
        request = request or uuid.uuid4().hex
        end = self._clock() + RETRY_SECONDS
        sent = False
        while True:
            link = None
            try:
                link = self._connected(now=write)
                return link.call(request, method, params, timeout)
            except Disconnected as exc:
                sent = sent or exc.sent
                unreachable = link is None and not sent
                if not write or unreachable or self._clock() >= end:
                    if write and sent:
                        raise Disconnected(f"{exc}; whether it was done there is not known yet", sent=True) from exc
                    raise
                self._sleep(1)

    def bundle(self, worker: str, base: str | None) -> dict:
        """The worker's branch and report, over a connection of its own: a big branch must not hold up the others."""
        link = self._open()
        try:
            return link.call(uuid.uuid4().hex, "bundle", {"worker": worker, "base": base}, BUNDLE_TIMEOUT)
        finally:
            link.close()

    def permit(self, perm_id: int, allow: bool) -> dict:
        raise HubError(f"{self.config.name}: only workers of this machine ask permission")

    @property
    def connected(self) -> bool:
        return bool(self._link and self._link.alive)

    def close(self) -> None:
        with self._lock:
            if self._link:
                self._link.close()

    def _connected(self, now: bool) -> Link:
        with self._lock:
            if self._link and self._link.alive:
                return self._link
            if not now and self._clock() < self._next_try:
                raise Disconnected(self._error or (self._link.reason if self._link else ""))
            try:
                self._link = self._open()
            except HubError as exc:
                self._error = str(exc)
                self._next_try = self._clock() + PAUSES[min(self._failures, len(PAUSES) - 1)]
                self._failures += 1
                raise Disconnected(self._error) from exc
            self._failures, self._error = 0, ""
            self._next_try = self._clock() + PAUSES[0]
            return self._link

    def _open(self) -> Link:
        link = self._connect(self.config)
        try:
            hello = link.call(uuid.uuid4().hex, "hello", {
                "protocol": PROTOCOL, "name": self.config.name, "tools": list(self.config.tools),
                "projects": {name: str(folder) for name, folder in self.config.projects.items()},
                "wanted": self.config.wanted, "roots": [str(root) for root in self.config.roots]}, HELLO_TIMEOUT)
            if not isinstance(hello, dict) or hello.get("protocol") != PROTOCOL:
                raise HubError(f"{self.config.name} has another version of asf-console: update the plugins on both")
        except HubError as exc:
            link.close()
            if "unexpected keyword" in str(exc):
                raise Disconnected(f"{self.config.name} has an older asf-console: update the plugins there") from exc
            raise Disconnected(str(exc)) from exc
        self.versions = hello
        return link
