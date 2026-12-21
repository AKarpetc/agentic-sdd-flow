"""The orchestrator's wake watcher: waits on the hub without a model while the session is idle.

Claude Code runs it from a Stop hook with asyncRewake; its exit 2 wakes the session with the text on stderr."""
from __future__ import annotations

import fcntl
import os
import re
import signal
import sqlite3
import subprocess
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from . import deliver
from .store import Hub, HubError

WAKE_KINDS = ("question", "request", "done", "alert", "event")
TIMEOUT_SECONDS = 86400
MARGIN_SECONDS = 120
INTERVAL = 2.0
COALESCE = 2.0
NO_NEWS = ("No hub messages for 24 h; nothing to do. Answer with one short line and wait: "
           "the hub wakes you when something arrives.")


def _news(h: Hub, name: str) -> bool:
    """Messages are waiting and the session is not in a turn (a working session gets them from its hooks)."""
    if not h.count_personal(name, WAKE_KINDS):
        return False
    return (h.session(name) or {}).get("state") != "working"


def watch(h: Hub, name: str, deadline: datetime, sleep: Callable[[float], None],
          clock: Callable[[], datetime], before_take: Callable[[], Callable[[], object] | None] | None = None) -> str:
    """The text to wake the session with, or NO_NEWS at the deadline.

    Messages stay unread until the moment of waking: joined over COALESCE, then taken and returned at once;
    `before_take` may return a callable that undoes it when the session took them first. A busy or
    failing hub is retried until the deadline: a watcher that dies is never started again."""
    while True:
        with suppress(HubError, sqlite3.Error):
            if _news(h, name):
                sleep(COALESCE)
                if _news(h, name):
                    restore = before_take() if before_take else None
                    text = None
                    try:
                        text = deliver.take(h, name, WAKE_KINDS)
                    finally:
                        if not text and callable(restore):
                            restore()
                    if text:
                        return text
        if clock() >= deadline:
            return NO_NEWS
        sleep(INTERVAL)


def _pid_file(state_dir: Path, name: str) -> Path:
    return state_dir / f"wake-{re.sub(r'[^A-Za-z0-9._-]', '', name)}.pid"


def is_watcher(pid: int) -> bool:
    """True when the process with this pid runs hub-wake.py, so a reused pid is never signalled."""
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "hub-wake.py" in out.stdout


def claim_watcher(state_dir: Path, name: str, pid: int, kill: Callable[[int, int], None] = os.kill,
                  is_watcher: Callable[[int], bool] = is_watcher) -> None:
    """Makes this process the session's only watcher: the previous one, if still a watcher, gets SIGTERM.

    Claims are serialised by a lock file, so two watchers started together cannot both survive."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = _pid_file(state_dir, name)
    with open(path.with_suffix(".lock"), "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            previous = int(path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            previous = 0
        if previous and previous != pid and is_watcher(previous):
            with suppress(ProcessLookupError, PermissionError):
                kill(previous, signal.SIGTERM)
        path.write_text(str(pid), encoding="utf-8")


def release_watcher(state_dir: Path, name: str, pid: int) -> None:
    """Removes the pid file while it still names this process."""
    path = _pid_file(state_dir, name)
    with suppress(OSError):
        if path.read_text(encoding="utf-8").strip() == str(pid):
            path.unlink()
