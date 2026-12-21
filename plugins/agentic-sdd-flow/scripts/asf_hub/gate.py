"""The Antigravity worker gate: which tool calls agy must ask the owner about before running them."""
from __future__ import annotations

import re

OWN_SERVER = "asf-hub"
DEFAULT_ASK = {
    "commands": [
        r"\bgit\s+push\b",
        r"\bgit\s+merge\b",
        r"\b(gh|glab)\s+(pr|mr)\s+(create|merge)\b",
        r"\b(helm|werf)\s+(upgrade|install|converge|deploy)\b",
        r"\bkubectl\s+(apply|delete|rollout|scale|patch)\b",
        r"\b(npm|pnpm|yarn|cargo|twine|poetry|gem)\s+publish\b",
        r"\bdotnet\s+nuget\s+push\b",
    ],
    "tools": [
        r"(create|merge|update|edit|delete|remove|comment|post|send|reply|publish|deploy|approve|transition"
        r"|assign|upload|trigger|play|retry|cancel)",
    ],
}


def merge_ask(ask: dict | None) -> dict:
    """The configured patterns; a key left out keeps the defaults."""
    ask = ask if isinstance(ask, dict) else {}
    return {key: [str(p) for p in ask[key]] if isinstance(ask.get(key), list) else list(default)
            for key, default in DEFAULT_ASK.items()}


def _search(patterns: list[str], text: str) -> re.Match | None:
    for pattern in patterns:
        found = re.search(pattern, text, re.IGNORECASE)
        if found:
            return found
    return None


def decision(payload: dict, ask: dict) -> dict | None:
    """`force_ask` with a reason for a call other people would see; None leaves agy's own decision."""
    call = payload.get("toolCall") if isinstance(payload, dict) else None
    if not isinstance(call, dict):
        return None
    args = call.get("args")
    if not isinstance(args, dict):
        args = {}
    if call.get("name") == "run_command":
        found = _search(ask["commands"], str(args.get("CommandLine") or ""))
        what = found.group(0) if found else ""
    elif call.get("name") == "call_mcp_tool" and args.get("ServerName") != OWN_SERVER:
        target = f"{args.get('ServerName') or '?'} {args.get('ToolName') or '?'}"
        found = _search(ask["tools"], str(args.get("ToolName") or ""))
        what = target
    else:
        return None
    if not found:
        return None
    return {"decision": "force_ask", "reason": f"{what}: needs the owner's yes"}
