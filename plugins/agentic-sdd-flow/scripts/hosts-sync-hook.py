#!/usr/bin/env python3
"""PostToolUse hook: an edit under .claude/{agents,skills,rules}/ resyncs the project's Antigravity copies.

Problems with the edited item come back to the agent as additional context. Never blocks: exit 0 on every path."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SOURCE_RE = re.compile(r"/\.claude/(?:(agents|skills|rules)/(?P<item>[^/]+)|agentic-sdd-flow\.json$)")


def edited_path(payload: dict) -> str:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return ""
    return str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")


def run(payload: dict) -> str:
    """The hook's stdout: empty when the sync was clean or the edit is not a source of the Antigravity copies."""
    path = edited_path(payload)
    match = SOURCE_RE.search(path)
    if not match:
        return ""
    import asf_config
    from asf_hosts import antigravity

    root = Path(asf_config.find_project_root(os.path.dirname(path)))
    core = Path(os.environ.get("ASF_HOSTS_CORE_ROOT") or Path(__file__).resolve().parents[1])
    plan = antigravity.plan(root, core)
    if plan.manifest is None:
        return ""
    item = (match.group("item") or "").removesuffix(".md")
    notes = list(plan.errors) + [w for w in plan.warnings if item and f"/{item}:" in w]
    if not plan.errors:
        _, _, conflicts = antigravity.apply(plan)
        notes += conflicts
    if not notes:
        return ""
    text = "Antigravity copies of .claude/ are not in sync (asf-hosts):\n" + "\n".join(f"- {n}" for n in notes)
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}})


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        out = run(payload) if isinstance(payload, dict) else ""
        if out:
            print(out)
    except Exception as exc:  # noqa: BLE001 — a hook failure must never stop the session
        print(f"hosts-sync-hook: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
