"""The Antigravity worker gate: which tool calls agy must ask the owner about before running them."""
from __future__ import annotations

import re

OWN_SERVER = "asf-hub"


VALUE = r"""(?:"[^"]*"|'[^']*'|\S+)"""


def _command(tool: str, value_options: str, verbs: str) -> str:
    """`tool`, any options before the subcommand (those in `value_options` take a value), then `verbs`."""
    return rf"\b{tool}\b(?:\s+(?:(?:{value_options})\s+{VALUE}|--?[\w-]+(?:=\S+)?))*\s+{verbs}"


KUBE_OPTIONS = r"-n|--namespace|--context|--kube-context|--kubeconfig"
DEFAULT_ASK = {
    "commands": [
        _command("git", r"-C|-c", r"push\b"),
        _command("git", r"-C|-c", r"merge(?![-\w])"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"(?:pr|mr)\s+(?:create|merge)\b"),
        _command(r"(?:helm|werf)", KUBE_OPTIONS, r"(?:upgrade|install|converge|deploy)\b"),
        _command("kubectl", KUBE_OPTIONS, r"(?:apply|delete|rollout|scale|patch)\b"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"release\s+(?:create|upload|edit|delete)\b"),
        r"\b(?:gh|glab)\s+api\b(?=.*\s(?:(?:-X|--method)[\s=]*(?:POST|PUT|PATCH|DELETE)\b"
        r"|(?:-f|-F|--field|--raw-field|--input)\s))",
        r"\b(npm|pnpm|yarn|cargo|twine|poetry|gem|uv)\s+publish\b",
        r"\btwine\s+upload\b",
        r"\b(?:docker|podman|buildah)\s+(?:image\s+)?push\b",
        r"\bdotnet\s+nuget\s+push\b",
    ],
    "tools": [
        r"\b(create|merge|update|edit|delete|remove|comment|post|send|reply|publish|deploy|approve|transition"
        r"|assign|upload|trigger|play|retry|cancel)\b",
    ],
}


READ_VERBS = ("get", "list", "search", "read", "fetch", "find", "show", "describe", "query", "view", "count")


JOINERS_RE = re.compile(r"\b(?:and|then|or)\b")


def is_write_tool(words: str, patterns: list[str]) -> bool:
    """A tool with a part, split at and/then/or, that matches a write pattern and does not start with a read verb.

    get_merge_request reads; get_and_delete_branch writes, and so does list_x_and_post_y: a doubt asks the owner."""
    for part in JOINERS_RE.split(words):
        first = part.split()[0] if part.split() else ""
        if first not in READ_VERBS and _search(patterns, part) is not None:
            return True
    return False


def tool_words(name: str) -> str:
    """An MCP tool name as lower-case words: postMessage, post_message and post-message are all "post message"."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return " ".join(re.split(r"[^A-Za-z0-9]+", spaced)).lower().strip()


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
        words = tool_words(str(args.get("ToolName") or ""))
        found = _search(ask["tools"], words) if is_write_tool(words, ask["tools"]) else None
        what = target
    else:
        return None
    if not found:
        return None
    return {"decision": "force_ask", "reason": f"{what}: needs the owner's yes"}
