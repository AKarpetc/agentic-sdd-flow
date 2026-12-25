#!/usr/bin/env python3
"""Session-state hook: turns Claude Code events into the session's state and status in the hub.

A session is recorded under ASF_HUB_SESSION, or as `<project>-<session id>-claude` when the project sets
`orchestration.trackSessions`. Never blocks the session: exit 0 and no output on every path."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from asf_hub import ASKS, redact  # noqa: E402

MAX_STATUS = 200
REPEAT_SECONDS = 60
BUSY_TIMEOUT = 0.3
QUESTIONS = {"permission_prompt": "blocked", "elicitation_dialog": "waiting", "agent_needs_input": "waiting"}
STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PostToolUse": "working",
    "Stop": "idle",
    "Interrupt": "idle",
    "SessionEnd": "done",
}
LEAVE_DONE = ("SessionStart", "UserPromptSubmit")
NAME_PART_RE = re.compile(r"[^A-Za-z0-9._-]+")


def mask(text: str) -> str:
    """The text with credentials replaced by ***, cut to MAX_STATUS characters."""
    return redact.mask(text, MAX_STATUS)


def transition(payload: dict) -> tuple[str, str | None] | None:
    """The (state, status) an event moves the session to; status None keeps the current one."""
    name = payload.get("hook_event_name")
    if name == "Notification":
        kind = payload.get("notification_type")
        message = str(payload.get("message") or "")
        if kind in QUESTIONS:
            return QUESTIONS[kind], mask(ASKS + message)
        return ("waiting", mask(message)) if kind == "idle_prompt" else None
    if name == "StopFailure":
        return "blocked", mask(f"error: {payload.get('error') or 'unknown'}")
    state = STATES.get(str(name))
    return (state, None) if state else None


def session_name(payload: dict) -> tuple[str, str | None] | None:
    """(name, project) the session is recorded under, or None when it is not tracked."""
    named = os.environ.get("ASF_HUB_SESSION")
    if named:
        return named, None
    import asf_config

    root = asf_config.find_project_root(payload.get("cwd") or None)
    orchestration = asf_config.orchestration_config(asf_config.load_config(root)) or {}
    if not orchestration.get("trackSessions"):
        return None
    project = NAME_PART_RE.sub("-", os.path.basename(root)).strip("-._")[:40] or "project"
    session = NAME_PART_RE.sub("", str(payload.get("session_id") or ""))[:6] or "nosess"
    return f"{project}-{session}-claude", project


def marker_path(session_id: str) -> Path:
    """The per-session mark, kept beside hub.db without importing the store on the hot path."""
    hub = Path(os.environ.get("ASF_HUB_DIR") or Path.home() / ".agentic-sdd-flow" / "hub")
    return hub / "state" / (NAME_PART_RE.sub("", session_id) or "unknown")


def recently_marked(marker: Path, state: str, status: str | None) -> bool:
    """True when the same state and status were recorded less than REPEAT_SECONDS ago."""
    try:
        mark = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (mark.get("state") == state and status is None
            and time.time() - float(mark.get("at") or 0) < REPEAT_SECONDS)


def record(payload: dict) -> None:
    """Writes the event's state to the hub unless it repeats a fresh mark."""
    change = transition(payload)
    if change is None:
        return
    state, status = change
    marker = marker_path(str(payload.get("session_id") or ""))
    if str(payload.get("hook_event_name")) not in LEAVE_DONE and recently_marked(marker, state, status):
        return
    target = session_name(payload)
    if target is not None:
        from asf_hub.store import Hub

        name, project = target
        event = str(payload.get("hook_event_name"))
        if event == "SessionEnd" and os.environ.get("ASF_HUB_WORKER") == "1":
            return  # a dispatched worker reports done itself; its supervisor handles an exit without it
        hub = Hub(busy_timeout=BUSY_TIMEOUT)
        try:
            current = hub.session(name) or {}
            if current.get("state") == "done" and event not in LEAVE_DONE:
                return
            if status is None and str(current.get("status") or "").startswith(ASKS):
                status = ""  # answered: the words must not come back with a later state
            hub.join(name, "claude", project=project)
            hub.set_status(name, state=state, status=status)
        finally:
            hub.close()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"state": state, "at": time.time()}), encoding="utf-8")


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if isinstance(payload, dict):
            record(payload)
    except Exception as exc:  # noqa: BLE001 — a hook failure must never stop the session
        print(f"session-state: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
