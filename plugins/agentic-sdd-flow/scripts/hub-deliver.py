#!/usr/bin/env python3
"""Delivery hook: hands the hub's messages for this session to the model while it runs.

Only in a hub session (ASF_HUB_SESSION: the orchestrator and its workers); exit 0 on every path."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BUSY_TIMEOUT = 0.3


def main() -> int:
    name = os.environ.get("ASF_HUB_SESSION")
    if not name:
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        from asf_hub import deliver
        from asf_hub.store import Hub

        hub = Hub(busy_timeout=BUSY_TIMEOUT)
        try:
            out = deliver.hook_output(str(payload.get("hook_event_name") or ""), payload, hub, name)
        finally:
            hub.close()
        if out:
            print(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 — a hook failure must never stop the session
        print(f"hub-deliver: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
