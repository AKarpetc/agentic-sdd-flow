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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="ask.json written by the supervisor")
    args = parser.parse_args(argv)
    if not os.environ.get("ASF_HUB_SESSION"):
        return 0
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return 0
    out = gate.decision(payload, load_ask(args.config))
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
