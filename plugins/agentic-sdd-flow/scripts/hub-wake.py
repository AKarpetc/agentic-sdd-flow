#!/usr/bin/env python3
"""Wake hook of the bot's orchestrator: a Stop hook with asyncRewake that waits on the hub while the session idles.

Only with ASF_HUB_WAKE=1 and ASF_HUB_SESSION; exit 0 at once otherwise or when the hub cannot be opened, exit 2 with
the messages on stderr to wake the session."""
from __future__ import annotations

import os
import signal
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BUSY_TIMEOUT = 2.0


def ignore_sigterm():
    """Ignores SIGTERM while messages are taken; the returned callable restores the previous handler."""
    previous = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    return lambda: signal.signal(signal.SIGTERM, previous)


def main() -> int:
    name = os.environ.get("ASF_HUB_SESSION")
    if not name or os.environ.get("ASF_HUB_WAKE") != "1":
        return 0
    sys.stdin.read()
    from asf_hub import wake
    from asf_hub.store import Hub, HubError, db_path, hub_dir

    if not db_path().exists():
        return 0
    try:
        hub = Hub(busy_timeout=BUSY_TIMEOUT)
    except (HubError, OSError) as exc:
        print(f"hub-wake: {exc}", file=sys.stderr)
        return 0
    state = hub_dir() / "state"
    try:
        wake.claim_watcher(state, name, os.getpid())
        deadline = hub.clock() + timedelta(seconds=wake.TIMEOUT_SECONDS - wake.MARGIN_SECONDS)
        text = wake.watch(hub, name, deadline, sleep=time.sleep, clock=hub.clock,
                          before_take=ignore_sigterm)
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"hub-wake: {exc}", file=sys.stderr)
        return 0
    finally:
        hub.close()
        wake.release_watcher(state, name, os.getpid())
    print(text, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
