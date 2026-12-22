#!/usr/bin/env python3
"""PreToolUse hook of Antigravity workers: makes agy ask the owner before calls other people would see.

Only inside a hub worker (ASF_HUB_SESSION); prints nothing and exits 0 on every other path."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from asf_hub import gate  # noqa: E402


def load_ask(path: str | None) -> dict:
    """The patterns from the gate's ask.json; an unreadable file asks with the defaults."""
    if not path:
        return gate.merge_ask(None)
    try:
        return gate.merge_ask(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return gate.merge_ask(None)


def receipt(payload: dict, session: str, post: bool) -> dict | None:
    """Records a write in the hub's receipts; a repeat of a done or unfinished one is denied, of an unconfirmed one
    checked or asked."""
    call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    try:
        from asf_hub import effects
        from asf_hub.store import Hub

        effect = effects.classify_agy(call, str(payload.get("cwd") or ""))
        if effect is None:
            return None
        hub = Hub(busy_timeout=1.0)
        try:
            if post:
                response = payload.get("tool_response")
                failed = bool(payload.get("error")) or (isinstance(response, dict) and response.get("isError") is True)
                output = payload.get("error") or response or ""
                effects.record(hub, effect, session, not failed,
                               output if isinstance(output, str) else json.dumps(output),
                               confirmed=failed or bool(response.strip() if isinstance(response, str) else response))
                return None
            out = effects.check(hub, effect)
        finally:
            hub.close()
    except Exception as exc:  # noqa: BLE001 — without the hub the owner is still asked
        print(f"agy-gate: {exc}", file=sys.stderr)
        return None
    if not out:
        return None
    return {"decision": "force_ask" if out["decision"] == "ask" else "deny", "reason": effects.reason(out)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="ask.json written by the supervisor")
    parser.add_argument("--post", action="store_true", help="PostToolUse: record how a write ended")
    parser.add_argument("--protect", action="append", default=[], help="a folder the worker may not touch unasked")
    args = parser.parse_args(argv)
    session = os.environ.get("ASF_HUB_SESSION")
    if not session:
        return 0
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    refusal = receipt(payload, session, args.post)
    if args.post:
        return 0
    out = refusal or gate.decision(payload, load_ask(args.config), protected=args.protect, home=str(Path.home()))
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
