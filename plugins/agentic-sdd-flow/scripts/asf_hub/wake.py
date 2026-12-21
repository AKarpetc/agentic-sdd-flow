"""The orchestrator's wake watcher: waits on the hub without a model while the session is idle.

Claude Code runs it from a Stop hook with asyncRewake; its exit 2 wakes the session with the text on stderr."""
from __future__ import annotations

import os
import re
import signal
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from . import deliver
from .store import Hub

WAKE_KINDS = ("question", "request", "done", "alert", "event")
TIMEOUT_SECONDS = 86400
MARGIN_SECONDS = 120
INTERVAL = 2.0
COALESCE = 2.0
NO_NEWS = ("No hub messages for 24 h; nothing to do. Answer with one short line and wait: "
           "the hub wakes you when something arrives.")


def watch(h: Hub, name: str, deadline: datetime, sleep: Callable[[float], None],
          clock: Callable[[], datetime]) -> str:
    """The text to wake the session with: the messages that arrived, joined over COALESCE, or NO_NEWS at the deadline."""
    while True:
        got = h.take_personal(name, WAKE_KINDS)
        if got:
            sleep(COALESCE)
            return deliver.render(got + h.take_personal(name, WAKE_KINDS))
        if clock() >= deadline:
            return NO_NEWS
        sleep(INTERVAL)


def claim_watcher(state_dir: Path, name: str, pid: int, kill: Callable[[int, int], None] = os.kill) -> None:
    """Makes this process the session's only watcher: the previous one gets SIGTERM."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / f"wake-{re.sub(r'[^A-Za-z0-9._-]', '', name)}.pid"
    try:
        previous = int(path.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        previous = 0
    if previous and previous != pid:
        with suppress(ProcessLookupError, PermissionError):
            kill(previous, signal.SIGTERM)
    path.write_text(str(pid), encoding="utf-8")
