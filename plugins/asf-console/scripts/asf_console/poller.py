"""Keeps the last known state of one machine while somebody looks at the page."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any

from asf_hub import redact

from .store import Store


class Poller:
    """Asks `host.state()` every `interval` seconds until nobody has read it for `idle` seconds.

    A machine behind a connection has a `store`: nobody waits for it, its last state is kept over a restart."""

    def __init__(self, name: str, host: Any, interval: float = 2.0, idle: float = 10.0, store: Store | None = None):
        self.name, self.host, self.store = name, host, store
        self.interval, self.idle = interval, idle
        self._state: dict = {"host": {"name": name}, "workers": [], "hidden": 0}
        self._known = False
        self._since: str | None = None
        self._error = ""
        self._all = False
        self._read_at = self._all_at = float("-inf")
        self._polling = threading.Lock()
        self._changed = threading.Condition()
        self._thread: threading.Thread | None = None
        self._closed = False
        if store and (kept := store.last_state(name)):
            self._state = kept

    def state(self, all_finished: bool = False) -> dict:
        """The last known state with `online`, `since` and `error` on the machine line; `online` is None before the
        first answer of a machine nobody waits for."""
        now = time.monotonic()
        with self._changed:
            fresh = now - self._read_at < self.idle and (self._all or not all_finished)
            self._read_at = now
            if all_finished:
                self._all_at = now
            if self.store:
                if not fresh:
                    self._wake()
                    self._changed.notify_all()
                fresh = True
        if not fresh:
            self.refresh()
        with self._changed:
            self._wake()
            workers, hidden = self._state["workers"], self._state["hidden"]
            if self._all and not all_finished:
                shown = [worker for worker in workers if not worker["old"]]
                workers, hidden = shown, hidden + len(workers) - len(shown)
            online = None if not self._known and not self._error else not self._error
            line = {**self._state["host"], "online": online, "since": self._since, "error": self._error}
            return {"host": line, "workers": workers, "hidden": hidden}

    def refresh(self) -> None:
        """Reads the machine now; after an error the last state stays, marked with the time it began."""
        with self._polling:
            all_finished = time.monotonic() - self._all_at < self.idle
            try:
                state, error = self.host.state(all_finished=all_finished), ""
                if self.store and (state["workers"] != self._state["workers"] or not self._known):
                    self.store.keep_state(self.name, state)
            except Exception as exc:  # whatever breaks one machine must not take the page down
                state, error = None, redact.scrub(str(exc)) or type(exc).__name__
            with self._changed:
                self._error = error
                if state is None:
                    self._since = self._since or datetime.now(timezone.utc).isoformat(timespec="seconds")
                else:
                    self._state, self._since, self._all, self._known = state, None, all_finished, True

    def refresh_within(self, seconds: float) -> None:
        """Reads the machine now, but waits no longer than this for an answer."""
        thread = threading.Thread(target=self.refresh, name=f"refresh-{self.name}", daemon=True)
        thread.start()
        thread.join(seconds)

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def _wake(self) -> None:
        if (self._thread is None or not self._thread.is_alive()) and not self._closed:
            self._thread = threading.Thread(target=self._loop, name=f"poll-{self.name}", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        if self.store:
            self.refresh()  # nobody waited for the first answer
        while True:
            with self._changed:
                self._changed.wait(self.interval)
                if self._closed or time.monotonic() - self._read_at >= self.idle:
                    self._thread = None
                    return
            self.refresh()
