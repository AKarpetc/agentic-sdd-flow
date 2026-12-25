#!/usr/bin/env python3
"""Task-context hook: brings the task file back into a session and asks the session to keep it up to date.

Only in a project with the `taskContext` block; exit 0 on every path."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if isinstance(payload, dict) and payload.get("hook_event_name"):
            from asf_hub import task_context

            out = task_context.handle(payload)
            if out:
                print(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 — a hook failure must never stop the session
        print(f"task-context: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
