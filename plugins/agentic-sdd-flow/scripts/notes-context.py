#!/usr/bin/env python3
"""SessionStart hook: the notes other sessions left in the hub for this project.

Exit 0 on every path; no output without a hub database, without notes or while memory is consolidated."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
BUSY_TIMEOUT = 0.5


def main() -> int:
    raw = sys.stdin.read()
    if os.environ.get("ASF_MEMORY_CONSOLIDATING") == "1":
        return 0
    try:
        from asf_hub import notes, store

        payload = json.loads(raw or "{}")
        cwd = payload.get("cwd") if isinstance(payload, dict) and isinstance(payload.get("cwd"), str) else None
        if not store.db_path().exists():
            return 0
        hub = store.Hub(busy_timeout=BUSY_TIMEOUT)
        try:
            block = notes.block(hub, notes.home_of(cwd))
        finally:
            hub.close()
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"notes-context: {exc}", file=sys.stderr)
        return 0
    if block:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": block}},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
