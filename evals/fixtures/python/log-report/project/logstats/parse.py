"""Parses access-log lines: `<timestamp> <METHOD> <path> <status> <latency>ms`."""

from __future__ import annotations

import re
from dataclasses import dataclass

LINE = re.compile(r"^(\S+) ([A-Z]+) (/\S*) (\d{3}) (\d+)ms$")


@dataclass(frozen=True)
class Entry:
    timestamp: str
    method: str
    path: str
    status: int
    latency_ms: int


def parse_line(line: str) -> Entry | None:
    """The entry a log line describes, or None when the line does not follow the format."""
    found = LINE.match(line.strip())
    if not found:
        return None
    timestamp, method, path, status, latency = found.groups()
    return Entry(timestamp, method, path, int(status), int(latency))
