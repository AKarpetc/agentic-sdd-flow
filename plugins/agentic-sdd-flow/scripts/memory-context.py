#!/usr/bin/env python3
"""SessionStart hook: the repository's memory block, once per session, so it never changes mid-session.

Exit 0 and no output without a memory database, while consolidating, or on any failure."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    raw = sys.stdin.read()
    if os.environ.get("ASF_MEMORY_CONSOLIDATING") == "1":
        return 0
    try:
        from asf_hub import memory

        payload = json.loads(raw or "{}")
        cwd = payload.get("cwd") if isinstance(payload, dict) and isinstance(payload.get("cwd"), str) else None
        mem = memory.Memory.open_existing()
        if mem is None:
            return 0
        try:
            block = mem.context(memory.scope_for(cwd or os.getcwd()))
        finally:
            mem.close()
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"memory-context: {exc}", file=sys.stderr)
        return 0
    if block:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": block}},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
