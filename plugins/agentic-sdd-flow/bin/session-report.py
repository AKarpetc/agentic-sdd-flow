#!/usr/bin/env python3
"""What a period of work looked like, counted from Claude Code's own transcripts: sessions, compactions, errors,
skills, agents, hook times and cost.

Reads ~/.claude/projects; Claude Code deletes a transcript after 30 days (`cleanupPeriodDays`)."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import usage  # noqa: E402
from asf_hub import redact  # noqa: E402

TOP = 15
ERROR_WIDTH = 90
DENIALS = ("was denied by", "doesn't want to proceed")
INTERRUPTED = "[Request interrupted by user"
PER_DAY = ("sessions", "prompts", "interrupts", "errors", "denied")


def transcripts_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def _entries(path: Path, since: datetime, until: datetime) -> Iterator[dict]:
    """The entries of the period; a line cut short or without a time is skipped."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
                when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00"))
                inside = since <= when <= until
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if inside:
                yield entry


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    parts = content if isinstance(content, list) else []
    return " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))


class _Count:
    def __init__(self) -> None:
        self.plain: Counter = Counter()
        self.errors: Counter = Counter()
        self.skills: Counter = Counter()
        self.agents: Counter = Counter()
        self.compacted: list[int] = []
        self.hook_ms: dict[str, list[int]] = defaultdict(list)
        self.hook_cancelled: Counter = Counter()
        self.messages: dict[str, tuple[bool, str, dict]] = {}

    def entry(self, entry: dict, subagent: bool, line_id: str) -> None:
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(message.get("usage"), dict):
            self.messages[str(message.get("id") or line_id)] = (subagent, str(message.get("model")), message["usage"])
        if entry.get("type") == "user" and not subagent:
            self._prompt(entry)
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict):
                self._block(block)
        self._system(entry)

    def _prompt(self, entry: dict) -> None:
        """What a person wrote, apart from prompts of `claude -p`; notifications and summaries are neither."""
        origin = entry.get("origin") if isinstance(entry.get("origin"), dict) else {}
        if origin.get("kind") == "human" or (not origin and entry.get("promptSource") == "typed"):
            self.plain["prompts"] += 1
        elif not origin and entry.get("promptSource") == "sdk":
            self.plain["scripted"] += 1

    def _block(self, block: dict) -> None:
        kind, args = block.get("type"), block.get("input") if isinstance(block.get("input"), dict) else {}
        if kind == "text" and str(block.get("text")).startswith(INTERRUPTED):
            self.plain["interrupts"] += 1
        elif kind == "tool_use" and block.get("name") == "Skill":
            self.skills[str(args.get("skill"))] += 1
        elif kind == "tool_use" and block.get("name") in ("Agent", "Task"):
            self.agents[str(args.get("subagent_type") or "general-purpose")] += 1
        elif kind == "tool_result" and block.get("is_error"):
            text = _text(block.get("content"))
            self.plain["errors"] += 1
            self.plain["denied"] += any(words in text for words in DENIALS)
            self.errors[redact.mask(" ".join(text.split()), ERROR_WIDTH)] += 1

    def _system(self, entry: dict) -> None:
        if entry.get("subtype") == "compact_boundary":
            meta = entry.get("compactMetadata") or {}
            self.plain["manual" if meta.get("trigger") == "manual" else "auto"] += 1
            self.compacted.append(int(meta.get("preTokens") or 0))
        hook = entry.get("attachment") if isinstance(entry.get("attachment"), dict) else {}
        event = str(hook.get("hookEvent"))
        if hook.get("type") == "hook_success" and hook.get("durationMs") is not None:
            self.hook_ms[event].append(int(hook["durationMs"]))
        elif hook.get("type") == "hook_cancelled":
            self.hook_cancelled[event] += 1
        for info in entry.get("hookInfos") or []:
            if info.get("durationMs") is not None:
                self.hook_ms["Stop"].append(int(info["durationMs"]))


def _cost(messages: dict[str, tuple[bool, str, dict]]) -> dict:
    pricing, spent, unpriced = usage.load_pricing(), {False: 0.0, True: 0.0}, set()
    for subagent, model, raw in messages.values():
        tokens = usage._tokens(raw)
        price = usage.cost_usd({"model": model, **tokens}, pricing)
        if price is not None:
            spent[subagent] += price
        elif any(tokens.values()):
            unpriced.add(model)
    return {"sessions": round(spent[False], 2), "subagents": round(spent[True], 2), "unpriced": sorted(unpriced)}


def _hooks(count: _Count) -> dict:
    out = {}
    for event in sorted(set(count.hook_ms) | set(count.hook_cancelled)):
        times = sorted(count.hook_ms.get(event) or [0])
        out[event] = {"runs": len(count.hook_ms.get(event) or []), "p50": times[len(times) // 2],
                      "p95": times[min(len(times) - 1, int(len(times) * 0.95))],
                      "cancelled": count.hook_cancelled[event]}
    return out


def collect(root: Path, since: datetime, until: datetime) -> dict:
    """The counts of the period over every project under `root`; no text of a prompt or an answer is kept."""
    count, sessions = _Count(), 0
    for path in sorted(root.glob("*/**/*.jsonl")):
        if path.stat().st_mtime < since.timestamp():
            continue
        subagent, seen = path.parent.parent != root, False
        for number, entry in enumerate(_entries(path, since, until)):
            count.entry(entry, subagent, f"{path}:{number}")
            seen = True
        sessions += seen and not subagent
    plain = count.plain
    return {"since": since.isoformat(), "until": until.isoformat(), "days": (until - since).total_seconds() / 86400,
            "sessions": sessions, "prompts": plain["prompts"], "scripted": plain["scripted"],
            "interrupts": plain["interrupts"],
            "compactions": {"auto": plain["auto"], "manual": plain["manual"],
                            "medianTokens": int(statistics.median(count.compacted)) if count.compacted else 0},
            "errors": plain["errors"], "denied": plain["denied"], "topErrors": [list(p) for p in count.errors.most_common(TOP)],
            "skills": [list(p) for p in count.skills.most_common()], "agents": [list(p) for p in count.agents.most_common()],
            "hooks": _hooks(count), "cost": _cost(count.messages)}


def lines(data: dict) -> list[str]:
    c, cost = data["compactions"], data["cost"]
    out = [f"{data['since'][:10]} … {data['until'][:10]}: sessions {data['sessions']}, prompts {data['prompts']} "
           f"(and {data['scripted']} of claude -p), interrupts {data['interrupts']}",
           f"compactions: {c['auto']} auto, {c['manual']} manual, median {c['medianTokens']} tokens before",
           f"cost: sessions ${cost['sessions']}, subagents ${cost['subagents']}"
           + (f"; no price for {', '.join(cost['unpriced'])}" if cost["unpriced"] else ""),
           f"tool errors: {data['errors']}, denied {data['denied']}"]
    out += [f"  {n} × {text}" for text, n in data["topErrors"]]
    out += [f"hook {event}: {h['runs']} runs, p50 {h['p50']} ms, p95 {h['p95']} ms, cancelled {h['cancelled']}"
            for event, h in data["hooks"].items()]
    out += [f"{name}: " + (", ".join(f"{key} {n}" for key, n in data[name][:TOP]) or "none") for name in ("skills", "agents")]
    return out


def compared(data: dict, before: dict) -> list[str]:
    """The same numbers per day, so periods of different length compare."""
    def rows(d: dict) -> dict:
        return {**{k: d[k] for k in PER_DAY}, "auto compactions": d["compactions"]["auto"],
                "cost, $": d["cost"]["sessions"] + d["cost"]["subagents"]}

    now, then = rows(data), rows(before)
    return [f"{key}: {now[key] / data['days']:.1f} a day, was {then[key] / before['days']:.1f}" for key in now]


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--days", type=float, default=14)
    parser.add_argument("--root", type=Path, default=None, help="transcripts folder (default ~/.claude/projects)")
    parser.add_argument("--save", type=Path, metavar="FILE", help="also write the numbers as JSON")
    parser.add_argument("--against", type=Path, metavar="FILE", help="compare with a saved report, per day")
    args = parser.parse_args(argv)
    until = now or datetime.now(timezone.utc)
    try:
        if args.days <= 0:
            raise ValueError("--days must be above 0")
        before = json.loads(args.against.read_text(encoding="utf-8")) if args.against else None
        data = collect(args.root or transcripts_dir(), until - timedelta(days=args.days), until)
        told = lines(data) + (compared(data, before) if before is not None else [])
        if args.save:
            args.save.parent.mkdir(parents=True, exist_ok=True)
            args.save.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        reason = exc if isinstance(exc, (OSError, ValueError)) else f"{args.against} is not a saved report"
        print(f"session-report: {reason}", file=sys.stderr)
        return 2
    print("\n".join(told))
    return 0


if __name__ == "__main__":
    sys.exit(main())
