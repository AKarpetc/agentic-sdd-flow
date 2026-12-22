#!/usr/bin/env python3
"""PreToolUse hook: before a command or a file edit, the verified memory records whose trigger it matches, each once
per session.

Exit 0 and no output without a memory database, while consolidating, or on any failure."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SEEN_DAYS = 2


def _seen_file(folder: Path, session: str) -> Path:
    return folder / "traps" / (re.sub(r"[^A-Za-z0-9_-]", "_", session)[:80] or "unknown")


def _prune(folder: Path) -> None:
    cutoff = time.time() - SEEN_DAYS * 86400
    for old in (folder / "traps").glob("*"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            continue


def main() -> int:
    raw = sys.stdin.read()
    if os.environ.get("ASF_MEMORY_CONSOLIDATING") == "1":
        return 0
    try:
        from asf_hub import memory

        payload = json.loads(raw or "{}")
        if not isinstance(payload, dict):
            return 0
        tool = str(payload.get("tool_name") or "")
        tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
        mem = memory.Memory.open_existing()
        if mem is None:
            return 0
        try:
            scope = memory.scope_for(cwd)
            root = memory._git(cwd, "rev-parse", "--show-toplevel") or cwd
            hits = [r for r in mem.traps(scope) if memory.trap_matches(r["trigger"], tool, tool_input, root)]
        finally:
            mem.close()
        if not hits:
            return 0
        folder = memory.memory_dir()
        seen_path = _seen_file(folder, str(payload.get("session_id") or ""))
        try:
            seen = set(json.loads(seen_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            seen = set()
        fresh = [r for r in hits if r["id"] not in seen]
        if not fresh:
            return 0
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        _prune(folder)
        seen_path.write_text(json.dumps(sorted(seen | {r["id"] for r in fresh})), encoding="utf-8")
        repo = re.sub(r"[^A-Za-z0-9._-]", "", scope.repo) or "user"
        block = "\n".join([f'<memory source="asf-hub" repo="{repo}">', memory.TRAP_LEAD,
                           *(memory.render(r) for r in fresh), "</memory>"])
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"memory-trap: {exc}", file=sys.stderr)
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": block}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
