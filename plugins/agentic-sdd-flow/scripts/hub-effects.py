#!/usr/bin/env python3
"""Side-effect hook of hub sessions: refuses a repeated MR, comment or other write, records the ones that run.

Only in a hub session (ASF_HUB_SESSION); exit 0 on every path, a refusal goes out as a PreToolUse deny."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BUSY_TIMEOUT = 1.0


def main() -> int:
    name = os.environ.get("ASF_HUB_SESSION")
    if not name:
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        from asf_hub import effects
        from asf_hub.store import Hub

        effect = effects.classify(str(payload.get("tool_name") or ""), payload.get("tool_input") or {},
                                  str(payload.get("cwd") or ""))
        if effect is None:
            return 0
        event = payload.get("hook_event_name")
        hub = Hub(busy_timeout=BUSY_TIMEOUT)
        try:
            if event == "PreToolUse":
                out = effects.begin(hub, effect, name)
                if out["decision"] != "proceed":
                    print(json.dumps({"hookSpecificOutput": {
                        "hookEventName": "PreToolUse", "permissionDecision": "deny",
                        "permissionDecisionReason": effects.reason(out)}}, ensure_ascii=False))
            elif event in ("PostToolUse", "PostToolUseFailure"):
                ok = event == "PostToolUse"
                output = payload.get("tool_response") if ok else payload.get("error")
                effects.finish(hub, effect["key"], ok, output if isinstance(output, str) else json.dumps(output))
        finally:
            hub.close()
    except Exception as exc:  # noqa: BLE001 — a hook failure must never stop the session
        print(f"hub-effects: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
