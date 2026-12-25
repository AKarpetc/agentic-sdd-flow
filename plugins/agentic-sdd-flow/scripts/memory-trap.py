#!/usr/bin/env python3
"""PreToolUse hook: before a command or a file edit, the verified memory records whose trigger it matches, each once
per session; a call without a session id shows them every time.

Exit 0 and no output without a memory database, while consolidating, or on any failure."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SEEN_DAYS = 2


def _seen_file(folder: Path, session: str) -> Path:
    return folder / "traps" / re.sub(r"[^A-Za-z0-9_-]", "_", session)[:80]


def _read_seen(path: Path) -> set[int]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def _write_seen(path: Path, seen: set[int]) -> None:
    """Replaces the file in one step, so a parallel hook never reads half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".seen-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(sorted(seen), out)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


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
        cwd = payload["cwd"] if payload.get("cwd") and isinstance(payload["cwd"], str) else os.getcwd()
        mem = memory.Memory.open_existing()
        if mem is None:
            return 0
        try:
            if not mem.has_traps():
                return 0
            scope = memory.scope_for(cwd)
            root = memory._git(cwd, "rev-parse", "--show-toplevel") or cwd
            hits = [r for r in mem.traps(scope) if memory.trap_matches(r["trigger"], tool, tool_input, root, cwd)]
            session = str(payload.get("session_id") or "")
            seen_path = _seen_file(memory.memory_dir(), session) if session else None
            seen = _read_seen(seen_path) if seen_path else set()
            fresh = [r for r in hits if r["id"] not in seen]
            if not fresh:
                return 0
            repo = re.sub(r"[^A-Za-z0-9._-]", "", scope.repo) or "user"
            block = "\n".join([f'<memory source="asf-hub" repo="{repo}">', memory.TRAP_LEAD,
                               *(memory.render(r) for r in fresh), "</memory>"])
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": block}},
                             ensure_ascii=False), flush=True)
            # Marked seen last: a hook killed by its timeout shows the trap again instead of losing it.
            mem.bump([r["id"] for r in fresh])
            if seen_path:
                _write_seen(seen_path, seen | {r["id"] for r in fresh})
                _prune(memory.memory_dir())
        finally:
            mem.close()
    except Exception as exc:  # noqa: BLE001 — the hook must never break the session
        print(f"memory-trap: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
