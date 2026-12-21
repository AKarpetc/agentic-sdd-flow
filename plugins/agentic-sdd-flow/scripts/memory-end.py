#!/usr/bin/env python3
"""SessionEnd hook: starts the memory consolidator in the background when candidates wait.

Exit 0 on every path; nothing while consolidating, so the consolidator's own model call never starts another."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    sys.stdin.read()
    try:
        from asf_hub import consolidate

        consolidate.spawn_if_pending()
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"memory-end: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
