"""Machine resources for workers: what is free, how many workers fit now, and the gate that refuses a start."""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .store import HubError, parse_ttl

GB = 1024 ** 3
DEFAULTS = {"workerMemoryGB": 6, "workerCpus": 3, "reserveMemory": 0.25, "reserveCpu": 0.2, "maxWorkers": None,
            "warmup": "10m", "pauseBelow": 0.10, "resumeAbove": 0.20, "guardInterval": 5, "guardCooldown": 60,
            "nice": 10}
UNKNOWN_LIMIT = 2
SWITCH = "ASF_HUB_RESOURCES"
SYSCTL_TIMEOUT = 5
BOOTTIME_RE = re.compile(r"sec\s*=\s*(\d+)")


class NoRoom(HubError):
    """No worker fits on the machine now."""


@dataclass
class Snapshot:
    total: int | None
    available: int | None
    cpus: int | None
    load: float | None
    boot: datetime | None


def _sysctl(key: str) -> str | None:
    try:
        out = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=SYSCTL_TIMEOUT,
                             check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def _int(text: str | None) -> int | None:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def _meminfo(text: str | None, key: str) -> int | None:
    match = re.search(rf"^{key}:\s+(\d+)\s*kB", text or "", re.MULTILINE)
    return int(match.group(1)) * 1024 if match else None


def _stamp(seconds: int | None) -> datetime | None:
    return datetime.fromtimestamp(seconds, timezone.utc) if seconds else None


def probe(system: str = sys.platform, sysctl: Callable[[str], str | None] = _sysctl,
          read: Callable[[str], str | None] = _read,
          loadavg: Callable[[], tuple[float, float, float]] = os.getloadavg,
          cpus: Callable[[], int | None] = os.cpu_count) -> Snapshot:
    """Total and available memory, cores, load (the higher of the 1- and 5-minute averages) and boot time; a value
    that cannot be read is None."""
    total = available = boot = None
    if system == "darwin":
        total = _int(sysctl("hw.memsize"))
        level = _int(sysctl("kern.memorystatus_level"))
        available = total * level // 100 if total and level is not None else None
        match = BOOTTIME_RE.search(sysctl("kern.boottime") or "")
        boot = _stamp(int(match.group(1))) if match else None
    elif system.startswith("linux"):
        info = read("/proc/meminfo")
        total, available = _meminfo(info, "MemTotal"), _meminfo(info, "MemAvailable")
        match = re.search(r"^btime\s+(\d+)", read("/proc/stat") or "", re.MULTILINE)
        boot = _stamp(int(match.group(1))) if match else None
    try:
        one, five, _ = loadavg()
        load: float | None = max(one, five)
    except OSError:
        load = None
    return Snapshot(total=total, available=available, cpus=cpus(), load=load, boot=boot)


def enabled() -> bool:
    """False when the owner turned the gate and the guard off with ASF_HUB_RESOURCES=off."""
    return os.environ.get(SWITCH, "on").strip().lower() != "off"


def settings(orch: dict | None) -> dict:
    """The `orchestration.resources` block with every missing key at its default."""
    raw = (orch or {}).get("resources")
    return {**DEFAULTS, **(raw if isinstance(raw, dict) else {})}


def _seconds(value: object, default: float) -> float:
    try:
        return parse_ttl(str(value)).total_seconds()
    except HubError:
        return default


@dataclass
class Capacity:
    slots: int
    by_memory: int | None
    by_cpu: int | None
    by_limit: int
    live: int
    warming: int
    limit: int
    snapshot: Snapshot
    settings: dict

    def reason(self) -> str:
        """Every limit with its numbers, in one line."""
        s, snap = self.settings, self.snapshot
        parts = []
        if self.by_memory is not None and snap.total and snap.available is not None:
            parts.append(f"memory {snap.available / GB:.1f} GB free of {snap.total / GB:.1f}, keeps "
                         f"{float(s['reserveMemory']) * snap.total / GB:.1f} in reserve, {float(s['workerMemoryGB'])} "
                         f"per worker → {self.by_memory}")
        else:
            parts.append("memory unknown")
        if self.by_cpu is not None:
            parts.append(f"cpu: load {snap.load:.1f} on {snap.cpus} cores, keeps {round(float(s['reserveCpu']) * 100)}%"
                         f", {s['workerCpus']} per worker → {self.by_cpu}")
        else:
            parts.append("cpu unknown")
        starting = f", {self.warming} starting" if self.warming else ""
        parts.append(f"workers {self.live} live of {self.limit}{starting} → {self.by_limit}")
        return "; ".join(parts)


def capacity(snap: Snapshot, live_started: list[datetime], s: dict, now: datetime) -> Capacity:
    """How many workers can start now; a worker younger than `warmup` counts at its full estimate."""
    live = [t for t in live_started if snap.boot is None or t >= snap.boot]
    warmup = timedelta(seconds=_seconds(s["warmup"], 600))
    warming = sum(1 for t in live if now - t < warmup)
    memory, cpu = float(s["workerMemoryGB"]) * GB, float(s["workerCpus"])
    by_memory = by_cpu = None
    if snap.total and snap.available is not None:
        room = snap.available - float(s["reserveMemory"]) * snap.total - warming * memory
        by_memory = max(0, math.floor(room / memory))
    if snap.cpus and snap.load is not None:
        room = (1 - float(s["reserveCpu"])) * snap.cpus - snap.load - warming * cpu
        by_cpu = max(0, math.floor(room / cpu))
    if s.get("maxWorkers"):
        limit = int(s["maxWorkers"])
    elif snap.total:
        limit = max(1, math.floor(0.5 * snap.total / memory))
    else:
        limit = UNKNOWN_LIMIT
    by_limit = max(0, limit - len(live))
    slots = min(v for v in (by_memory, by_cpu, by_limit) if v is not None)
    return Capacity(slots=slots, by_memory=by_memory, by_cpu=by_cpu, by_limit=by_limit, live=len(live),
                    warming=warming, limit=limit, snapshot=snap, settings=s)


def admit(cap: Capacity) -> None:
    """Raises NoRoom when no worker fits now."""
    if cap.slots < 1:
        raise NoRoom(f"cannot start a worker: {cap.reason()}. Wait for a worker to finish or free memory; "
                     f"--ignore-resources starts it anyway")


def decide(free_share: float | None, me: int, running: list[int], paused: list[int], s: dict,
           since_last: float | None) -> str | None:
    """The guard's move for run `me`: "pause", "resume" or None. `running` and `paused` are live run ids, oldest
    first; `since_last` is the seconds since any guard last acted."""
    cooled = since_last is None or since_last >= float(s["guardCooldown"])
    if me in paused:
        if not running or free_share is None:
            return "resume"
        if free_share >= float(s["resumeAbove"]) and paused[0] == me and cooled:
            return "resume"
        return None
    if free_share is None or not cooled or len(running) < 2 or running[-1] != me:
        return None
    return "pause" if free_share < float(s["pauseBelow"]) else None
