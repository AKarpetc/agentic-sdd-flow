"""Token usage of one agent transcript, summed per model, and its price from pricing.json."""

from __future__ import annotations

import json
import os
import re

DEFAULT_PRICING = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pricing.json")
DATE_SUFFIX = re.compile(r"-\d{8}$")
TOKEN_FIELDS = ("input", "cacheRead", "cacheWrite5m", "cacheWrite1h", "output")


def load_pricing(path: str | None = None) -> dict:
    with open(path or DEFAULT_PRICING, encoding="utf-8") as handle:
        return json.load(handle)


def _tokens(usage: dict) -> dict:
    """Without a TTL split the whole cache write is priced as the 5-minute kind."""
    split = usage.get("cache_creation")
    if isinstance(split, dict):
        write_5m = int(split.get("ephemeral_5m_input_tokens") or 0)
        write_1h = int(split.get("ephemeral_1h_input_tokens") or 0)
    else:
        write_5m = int(usage.get("cache_creation_input_tokens") or 0)
        write_1h = 0
    return {"input": int(usage.get("input_tokens") or 0),
            "cacheRead": int(usage.get("cache_read_input_tokens") or 0),
            "cacheWrite5m": write_5m,
            "cacheWrite1h": write_1h,
            "output": int(usage.get("output_tokens") or 0)}


def read_transcript(path: str) -> list[dict]:
    """One row per model; a message streamed as several lines with one id counts once (the last line wins), and a
    message with all-zero usage (Claude Code's `<synthetic>` lines) adds no row."""
    messages: dict[str, tuple[str, dict]] = {}
    with open(path, encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            message = entry.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
                continue
            tokens = _tokens(message["usage"])
            if not any(tokens.values()):
                continue
            key = str(message.get("id") or f"line-{number}")
            messages[key] = (str(message.get("model") or "unknown"), tokens)
    rows: dict[str, dict] = {}
    for model, tokens in messages.values():
        row = rows.setdefault(model, dict({"model": model}, **{name: 0 for name in TOKEN_FIELDS}))
        for name in TOKEN_FIELDS:
            row[name] += tokens[name]
    return list(rows.values())


def cost_usd(row: dict, pricing: dict) -> float | None:
    """None when the model, with any `-YYYYMMDD` suffix removed, is not in the table."""
    prices = pricing.get("models", {}).get(DATE_SUFFIX.sub("", str(row.get("model") or "")))
    if prices is None:
        return None
    return sum(row.get(name, 0) * prices[name] for name in TOKEN_FIELDS) / 1_000_000
