"""One worker's conversation: its brief, its work and its hub messages in order.

An event is `{at, kind, text, tool, who}`; kinds are task, prompt, message, command, edit, read, tool, subagent,
permission, result, hub_in and hub_out, where `who` is the other side and `tool` the message kind."""
from __future__ import annotations

import glob
import json
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from asf_hub import dispatch, events, redact

BRIEF_RE = re.compile(r"Read the brief (.+?) first")
SERVICE_PROMPTS = ("You are worker ", "Instruction from orchestrator ")
HUB_TOOL_RE = re.compile(r"asf-hub.*hub_")
CACHED_FILES = 16

_cache: OrderedDict[str, tuple[tuple[int, int], list[dict]]] = OrderedDict()
_lock = threading.Lock()


def _event(kind: str, text: str, at: str | None = None, tool: str = "", who: str = "") -> dict:
    return {"at": at, "kind": kind, "text": text, "tool": tool, "who": who}


def _when(at: str | None, fallback: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(at or "")
    except ValueError:
        return fallback
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def brief_path(run: dict) -> str | None:
    """The path of the brief named in the run's first prompt."""
    try:
        prompt = next((a for a in json.loads(run["argv"]) if isinstance(a, str) and BRIEF_RE.search(a)), "")
    except (TypeError, ValueError):
        return None
    match = BRIEF_RE.search(prompt)
    return match.group(1) if match else None


def _task(path: str) -> str:
    try:
        return redact.scrub(Path(path).read_text(encoding="utf-8", errors="replace")).strip() or path
    except OSError:
        return path


def _claude_transcript(conversation: str) -> Path | None:
    home = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    found = glob.glob(os.path.join(glob.escape(home), "projects", "*", f"{glob.escape(conversation)}.jsonl"))
    return Path(found[0]) if found else None


def _read(path: Path) -> list[dict]:
    """The shown events of a transcript or log; a file that has not changed is not read again."""
    try:
        stat = path.stat()
    except OSError:
        return []
    key, stamp = str(path), (stat.st_size, stat.st_mtime_ns)
    with _lock:
        if key in _cache and _cache[key][0] == stamp:
            _cache.move_to_end(key)
            return _cache[key][1]
    out = _shown(events.read(path, full=True))
    with _lock:
        _cache[key] = (stamp, out)
        _cache.move_to_end(key)
        while len(_cache) > CACHED_FILES:
            _cache.popitem(last=False)
    return out


def _shown(raw: list[dict]) -> list[dict]:
    """Without usage, the hub's own prompts and calls, and a result that repeats the last message."""
    out: list[dict] = []
    said = ""
    for e in raw:
        kind, text = e["kind"], e["text"]
        if kind == "usage" or not text:
            continue
        if kind == "prompt" and text.startswith(SERVICE_PROMPTS):
            continue
        if kind == "tool" and HUB_TOOL_RE.search(e["tool"] or text):
            continue
        if kind == "result" and text in (said, "end_turn"):
            continue
        said = text if kind == "message" else said
        out.append(_event(kind, text, e["at"], e["tool"]))
    return out


def collect(runs: list[dict], messages: list[dict]) -> list[dict]:
    """The conversation of one worker from its run rows and the hub messages it sent or got."""
    keyed: list[tuple[datetime, dict]] = []
    briefs: set[str] = set()
    sources: set[str] = set()
    names = {run["name"] for run in runs}
    for run in sorted(runs, key=lambda r: r["id"]):
        started = _when(run["started_at"], datetime.min.replace(tzinfo=timezone.utc))
        brief = brief_path(run)
        if brief and brief not in briefs:
            briefs.add(brief)
            keyed.append((started, _event("task", _task(brief), run["started_at"])))
        log = Path(run["log"])
        conversation = run.get("conversation") or dispatch.conversation_id(log)
        source = (_claude_transcript(conversation) if conversation and run["tool"] == "claude" else None) or log
        if str(source) in sources:
            continue
        sources.add(str(source))
        moment = started
        for event in _read(source):
            moment = _when(event["at"], moment)
            keyed.append((moment, event))
    for m in messages:
        inward = m["recipient"] in names
        keyed.append((_when(m["at"], datetime.max.replace(tzinfo=timezone.utc)),
                      _event("hub_in" if inward else "hub_out", redact.scrub(m["text"]), m["at"], m["kind"],
                             m["sender"] if inward else m["recipient"])))
    return [event for _, event in sorted(keyed, key=lambda pair: pair[0])]
