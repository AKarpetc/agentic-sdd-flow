"""One event model for worker logs: Claude Code transcripts and `claude -p` stream-json, Antigravity ACP streams.

An event is `{at, kind, text, tool, path, id}`; kinds are prompt, message, command, edit, read, tool, subagent,
permission, usage (with `usage`) and result."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .redact import mask, scrub

MAX_TEXT = 300
MAX_FULL_TEXT = 20_000
ACTIONS = ("command", "edit", "tool", "subagent", "permission")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READ_TOOLS = ("Read", "Grep", "Glob")
SUBAGENT_TOOLS = ("Agent", "Task")
ACP_KINDS = {"execute": "command", "edit": "edit", "read": "read", "delete": "edit", "move": "edit"}
CLAUDE_USAGE = {"input": "input_tokens", "output": "output_tokens", "cacheRead": "cache_read_input_tokens",
                "cacheWrite": "cache_creation_input_tokens"}
ACP_USAGE = {"input": "inputTokens", "output": "outputTokens", "cacheRead": "cachedReadTokens",
             "cacheWrite": "cachedWriteTokens"}


def _event(kind: str, text: object, at: object = None, tool: str = "", path: str = "", id_: str = "") -> dict:
    at = str(at)[:-1] + "+00:00" if isinstance(at, str) and at.endswith("Z") else at
    return {"at": at or None, "kind": kind, "text": str(text or ""), "tool": tool, "path": path, "id": id_}


def _short(text: str) -> str:
    return mask(" ".join(text.split()), MAX_TEXT)


@lru_cache(maxsize=20_000)  # a growing transcript is read again and again
def _full(text: str) -> str:
    text = scrub(text).strip()
    return text if len(text) <= MAX_FULL_TEXT else text[:MAX_FULL_TEXT - 1] + "…"


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    return int(value) if isinstance(value, str) and value.isdigit() else 0


def _usage(raw: dict, names: dict) -> dict:
    return {key: _int(raw.get(field)) for key, field in names.items()}


def _lines(path: Path, tail_bytes: int | None = None) -> list[dict]:
    """The JSON lines of the file, streamed; with `tail_bytes` only those that start in its last bytes."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            if tail_bytes:
                handle.seek(0, 2)
                size = handle.tell()
                if size > tail_bytes:
                    handle.seek(size - tail_bytes)
                    handle.readline()
                else:
                    handle.seek(0)
            out = [entry for entry in map(_json, handle) if entry is not None]
    except OSError:
        return []
    return out


def _json(line: str) -> dict | None:
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def _claude_tool(block: dict, at: object) -> dict:
    name, args = str(block.get("name") or ""), block.get("input")
    if not isinstance(args, dict):
        args = {}
    tid = str(block.get("id") or "")
    if name == "Bash":
        return _event("command", args.get("command"), at, name, id_=tid)
    if name in EDIT_TOOLS:
        target = str(args.get("file_path") or args.get("notebook_path") or "")
        return _event("edit", target, at, name, target, tid)
    if name in READ_TOOLS:
        target = str(args.get("file_path") or args.get("path") or "")
        return _event("read", target or args.get("pattern"), at, name, target, tid)
    if name in SUBAGENT_TOOLS:
        return _event("subagent", args.get("description") or args.get("subagent_type"), at, name, id_=tid)
    return _event("tool", name, at, name, id_=tid)


def _read_claude(entries: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set = set()
    usage: dict[tuple, dict] = {}  # one usage event per message, updated by its later lines
    for e in entries:
        kind, at, message = e.get("type"), e.get("timestamp"), e.get("message")
        if e.get("isSidechain") or e.get("isMeta"):
            continue
        if kind == "user" and isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                out.append(_event("prompt", content, at))
            elif isinstance(content, list):
                texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                if texts:
                    out.append(_event("prompt", "\n".join(str(t) for t in texts), at))
        elif kind == "assistant" and isinstance(message, dict):
            key = (message.get("id"), e.get("requestId"))
            if key == (None, None):
                key = ("line", e.get("uuid") or len(out))
            if isinstance(message.get("usage"), dict):
                if key not in usage:
                    usage[key] = dict(_event("usage", "", at))
                    out.append(usage[key])
                usage[key]["usage"] = _usage(message["usage"], CLAUDE_USAGE)
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                mark = (key, block.get("id") or json.dumps(block, sort_keys=True))
                if mark in seen:
                    continue
                seen.add(mark)
                if block.get("type") == "text":
                    out.append(_event("message", block.get("text"), at))
                elif block.get("type") == "tool_use":
                    out.append(_claude_tool(block, at))
        elif kind == "result":
            out.append(_event("result", e.get("result") or e.get("subtype"), at))
    return out


def _read_acp(entries: list[dict]) -> list[dict]:
    out: list[dict] = []
    chunks: dict[str, dict] = {}
    calls: set = set()
    turn: dict | None = None
    for e in entries:
        method, params, at = e.get("method"), e.get("params"), e.get("at")
        if not isinstance(params, dict):
            params = {}
        if method == "session/prompt":
            text = "\n".join(str(p.get("text") or "") for p in params.get("prompt") or [] if isinstance(p, dict))
            out.append(_event("prompt", text, at))
        elif method == "session/request_permission":
            call = params.get("toolCall")
            if not isinstance(call, dict):
                call = {}
            out.append(_event("permission", call.get("title") or call.get("name"), at))
        elif method == "session/update":
            update = params.get("update")
            if not isinstance(update, dict):
                update = {}
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                mid = str(update.get("messageId") or len(out))
                piece = str(_dict(update.get("content")).get("text") or "")
                if mid in chunks:
                    chunks[mid]["text"] += piece
                else:
                    chunks[mid] = _event("message", piece, at)
                    out.append(chunks[mid])
            elif kind in ("tool_call", "tool_call_update") and update.get("toolCallId") not in calls:
                calls.add(update.get("toolCallId"))
                mapped = ACP_KINDS.get(str(update.get("kind") or ""), "tool")
                raw = update.get("rawInput")
                if not isinstance(raw, dict):
                    raw = {}
                where = next((str(loc.get("path")) for loc in update.get("locations") or []
                              if isinstance(loc, dict) and loc.get("path")), "")
                text = raw.get("CommandLine") if mapped == "command" else (where or update.get("title"))
                out.append(_event(mapped, text or update.get("title"), at, tool=str(update.get("name") or ""),
                                  path=where, id_=str(update.get("toolCallId") or "")))
            elif kind == "usage_update":
                turn_usage = _dict(_dict(update.get("_meta")).get("antigravity")).get("turnUsage")
                if isinstance(turn_usage, dict):
                    turn = turn_usage
        elif "result" in e and isinstance(e.get("result"), dict) and "stopReason" in e["result"]:
            final = e["result"].get("usage") if isinstance(e["result"].get("usage"), dict) else turn
            if final:
                out.append(dict(_event("usage", "", at), usage=_usage(final, ACP_USAGE)))
            turn = None
            out.append(_event("result", e["result"].get("stopReason"), at))
    if turn:
        out.append(dict(_event("usage", ""), usage=_usage(turn, ACP_USAGE)))
    return out


def read(path: Path | str, tail_bytes: int | None = None, full: bool = False) -> list[dict]:
    """The events of a worker log or transcript, in order; an unreadable file has none.

    `tail_bytes` reads only the end of a big log (the last action, recent tokens); `full` keeps the line breaks and
    up to MAX_FULL_TEXT characters of each text instead of one short line."""
    entries = _lines(Path(path), tail_bytes)
    if not entries:
        return []
    out = _read_acp(entries) if "jsonrpc" in entries[0] else _read_claude(entries)
    for event in out:
        event["text"] = (_full if full else _short)(event["text"])
    return out


def usage_total(events: list[dict]) -> dict:
    """Tokens of all `usage` events: input, output, cacheRead, cacheWrite."""
    total = {key: 0 for key in CLAUDE_USAGE}
    for event in events:
        for key, value in (event.get("usage") or {}).items():
            total[key] += value
    return total


def last_action(events: list[dict]) -> dict | None:
    """The latest command, edit, tool call, subagent or permission request."""
    return next((e for e in reversed(events) if e["kind"] in ACTIONS), None)


CONTEXT_TAIL_MAX = 4_000_000
CONTEXT_TAIL = 262144


def context(path: Path | str, tail_bytes: int = CONTEXT_TAIL) -> dict:
    """How full the worker's window is: `used` tokens, the window `size` when the log states it, the `model`; a tail
    with no answer of the worker itself (subagent lines, a long tool output) is read again, longer."""
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = 0
    while True:
        out = _context(path, tail_bytes)
        if out["used"] or tail_bytes <= 0 or tail_bytes >= min(size, CONTEXT_TAIL_MAX):
            return out
        tail_bytes = min(tail_bytes * 8, CONTEXT_TAIL_MAX)


def _context(path: Path | str, tail_bytes: int) -> dict:
    out: dict = {"used": 0, "size": None, "model": ""}
    entries = _lines(Path(path), tail_bytes)
    if not entries:
        return out
    if "jsonrpc" in entries[0] or any("jsonrpc" in e for e in entries[:3]):
        for e in entries:
            update = _dict(_dict(e.get("params")).get("update"))
            if update.get("sessionUpdate") == "usage_update":
                out["used"], out["size"] = _int(update.get("used")), _int(update.get("size")) or None
        return out
    for e in entries:
        if e.get("type") == "system" and e.get("subtype") == "init" and e.get("model"):
            out["model"] = str(e["model"])
        message = _dict(e.get("message"))
        usage = _dict(message.get("usage"))
        if e.get("parent_tool_use_id") or e.get("isSidechain"):
            continue  # a subagent's window, not the worker's
        if e.get("type") == "assistant" and usage:
            out["used"] = sum(_int(usage.get(k)) for k in ("input_tokens", "cache_read_input_tokens",
                                                           "cache_creation_input_tokens"))
            if not out["model"] and message.get("model"):
                out["model"] = str(message["model"])
    return out
