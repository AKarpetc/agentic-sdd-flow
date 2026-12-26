"""Hub brief: who needs the owner, who works or went silent, failed runs and locks, in a few lines."""
from __future__ import annotations

from datetime import datetime, timedelta

from . import dispatch, permits, schedule
from .store import STATES, Hub, local_time

MAX_CHARS = 1500
MAX_ROWS = 6
STATUS_WIDTH = 70
SILENT = timedelta(minutes=10)
FAILED_WINDOW = timedelta(hours=24)
ATTENTION = ("blocked", "waiting")
FAILED = ("failed", "lost", "stopped")


def _minutes(hub: Hub, iso: str | None) -> int:
    """Whole minutes from `iso` to the hub clock; 0 when unknown."""
    if not iso:
        return 0
    return max(0, int((hub.clock() - datetime.fromisoformat(iso)).total_seconds() // 60))


def collect(hub: Hub, projects: list[str] | None = None) -> dict:
    """The brief as data: state counts of live sessions, those needing the owner, working ones, runs, locks.

    With `projects`, only sessions and runs of those projects count."""
    keep = set(projects or [])
    dispatch.close_orphan_permits(hub)
    sessions = [s for s in hub.sessions() if not keep or s["project"] in keep]
    live = [s for s in sessions if s["state"] != "done" and s["presence"] != "lost"]
    counts = {state: n for state in STATES if (n := sum(1 for s in live if s["state"] == state))}
    attention = sorted((s for s in live if s["state"] in ATTENTION),
                       key=lambda s: (ATTENTION.index(s["state"]), s["status_at"] or ""))
    working = [s for s in live if s["state"] == "working"]
    runs = [r for r in dispatch.runs(hub, limit=200) if not keep or r["project"] in keep]
    since = hub.clock() - FAILED_WINDOW
    failed = [r for r in runs if r["state"] in FAILED
              and r["ended_at"] and datetime.fromisoformat(r["ended_at"]) >= since]
    return {
        "counts": counts,
        "hidden": len(sessions) - len(live),
        "attention": [{"name": s["name"], "state": s["state"], "status": s["status"], "task": s["task"],
                       "minutes": _minutes(hub, s["status_at"])} for s in attention],
        "working": [{"name": s["name"], "task": s["task"], "minutes": s["age_min"],
                     "silent": s["age_min"] >= SILENT.total_seconds() // 60} for s in working],
        "runs_alive": sum(1 for r in runs if r["alive"]),
        "failed_runs": [{"id": r["id"], "name": r["name"], "state": r["state"], "exit_code": r["exit_code"],
                         "card": r["card"]} for r in failed],
        "locks": len(hub.locks()),
        "permissions": [{"id": p["id"], "line": permits.line(p)} for p in permits.pending(hub, projects or None)],
        "missed": [{"key": s["key"], "at": s["last_due"], "outcome": s["outcome"]} for s in schedule.missed(hub, projects)],
        "scheduled": [{"key": s["key"], "at": s["next_at"], "outcome": s["outcome"]}
                      for s in schedule.listing(hub, projects)],
    }


def _cut(text: str, width: int = STATUS_WIDTH) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 1] + "…"


def _section(title: str, rows: list[str]) -> list[str]:
    if not rows:
        return []
    shown = rows[:MAX_ROWS]
    more = [f"  +{len(rows) - MAX_ROWS} more"] if len(rows) > MAX_ROWS else []
    return [title, *shown, *more]


def lines(data: dict) -> list[str]:
    """The brief as text for a terminal or a chat message, at most MAX_CHARS long."""
    if not any(data[k] for k in ("counts", "failed_runs", "runs_alive", "permissions", "missed", "scheduled")):
        return ["no active sessions"]
    total = sum(data["counts"].values())
    parts = [f"{total} sessions: " + " · ".join(f"{n} {state}" for state, n in data["counts"].items())]
    if data["hidden"]:
        parts.append(f"{data['hidden']} done/lost hidden")
    parts.append(f"{data['runs_alive']} runs alive")
    parts.append(f"{data['locks']} locks")
    out = [" | ".join(parts)]
    out += _section("Needs you:", [f"  🔐 {_cut(p['line'], STATUS_WIDTH + 30)}" for p in data["permissions"]] + [
        f"  {'!' if s['state'] == 'blocked' else '?'} {s['name']} {s['state']} {s['minutes']} min"
        + (f" [{_cut(s['task'], 30)}]" if s["task"] else "") + (f" — {_cut(s['status'])}" if s["status"] else "")
        for s in data["attention"]])
    out += _section("Working:", [
        f"  {s['name']}" + (f" [{_cut(s['task'], 30)}]" if s["task"] else "")
        + (f" silent {s['minutes']} min" if s["silent"] else "")
        for s in data["working"]])
    out += _section("Failed runs (24 h):", [
        f"  #{r['id']} {r['name']} {r['card']} {r['state']}"
        + (f", code {r['exit_code']}" if r["exit_code"] is not None else "")
        for r in data["failed_runs"]])
    out += _section("Missed runs (24 h):", [f"  {s['key']} {local_time(s['at'])} — {_cut(s['outcome'])}" for s in data["missed"]])
    out += _section("Scheduled:", [
        f"  {s['key']} {local_time(s['at'])}" + (f" — {_cut(s['outcome'])}" if s["outcome"].startswith("waiting") else "")
        for s in data["scheduled"]])
    text = "\n".join(out)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS - 1] + "…"
    return text.split("\n")
