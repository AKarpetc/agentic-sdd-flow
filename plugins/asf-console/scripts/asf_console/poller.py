"""Keeps the last known state of one machine while somebody looks at the page."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any


class Poller:
    """Asks `host.state()` every `interval` seconds until nobody has read it for `idle` seconds."""

    def __init__(self, name: str, host: Any, interval: float = 2.0, idle: float = 10.0):
        self.name, self.host = name, host
        self.interval, self.idle = interval, idle
        self._state: dict = {"host": {"name": name}, "workers": [], "hidden": 0}
        self._since: str | None = None
        self._error = ""
        self._all = False
        self._read_at = self._all_at = float("-inf")
        self._polling = threading.Lock()
        self._changed = threading.Condition()
        self._thread: threading.Thread | None = None
        self._closed = False

    def state(self, all_finished: bool = False) -> dict:
        """The last known state with `online`, `since` and `error` on the machine line."""
        now = time.monotonic()
        with self._changed:
            fresh = now - self._read_at < self.idle and (self._all or not all_finished)
            self._read_at = now
            if all_finished:
                self._all_at = now
        if not fresh:
            self.refresh()
        with self._changed:
            self._wake()
            workers, hidden = self._state["workers"], self._state["hidden"]
            if self._all and not all_finished:
                shown = [worker for worker in workers if not worker["old"]]
                workers, hidden = shown, hidden + len(workers) - len(shown)
            line = {**self._state["host"], "online": self._since is None, "since": self._since, "error": self._error}
            return {"host": line, "workers": workers, "hidden": hidden}

    def refresh(self) -> None:
        """Reads the machine now; after an error the last state stays, marked with the time it began."""
        with self._polling:
            all_finished = time.monotonic() - self._all_at < self.idle
            try:
                state, error = self.host.state(all_finished=all_finished), ""
            except Exception as exc:  # whatever breaks one machine must not take the page down
                state, error = None, str(exc) or type(exc).__name__
            with self._changed:
                self._error = error
                if state is None:
                    self._since = self._since or datetime.now(timezone.utc).isoformat(timespec="seconds")
                else:
                    self._state, self._since, self._all = state, None, all_finished

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def _wake(self) -> None:
        if self._thread is None and not self._closed:
            self._thread = threading.Thread(target=self._loop, name=f"poll-{self.name}", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while True:
            with self._changed:
                self._changed.wait(self.interval)
                if self._closed or time.monotonic() - self._read_at >= self.idle:
                    self._thread = None
                    return
            self.refresh()
