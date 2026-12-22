"""Worker permission requests: asked by a worker's supervisor, decided once by the owner or the orchestrator.

A request waits as long as it takes; only the worker's end makes it `gone`."""
from __future__ import annotations

from .redact import mask
from .store import MAX_STATUS, OWNER, Hub, HubError, check_name, local_time

MAX_TITLE = 200


def get(h: Hub, perm_id: int) -> dict:
    row = h.db.execute("SELECT * FROM permissions WHERE id = ?", (int(perm_id),)).fetchone()
    if not row:
        raise HubError(f"no permission request #{perm_id}: list the open ones with asf-hub permits")
    return dict(row)


def pending(h: Hub, projects: list[str] | None = None) -> list[dict]:
    """Open requests, oldest first; only these projects when given."""
    rows = [dict(r) for r in h.db.execute("SELECT * FROM permissions WHERE state = 'pending' ORDER BY id")]
    return [r for r in rows if not projects or r["project"] in projects]


def decided(h: Hub, limit: int = 50) -> list[dict]:
    """The latest requests that are no longer open, newest first."""
    return [dict(r) for r in h.db.execute("SELECT * FROM permissions WHERE state != 'pending' ORDER BY id DESC "
                                          "LIMIT ?", (limit,))]


def line(p: dict) -> str:
    """One request as the owner reads it."""
    why = f" ({p['reason']})" if p["reason"] else ""
    return f"#{p['id']} {p['worker']} asks: {p['title']}{why}"


def ask(h: Hub, run: dict, title: str, reason: str = "", detail: str = "") -> dict:
    """Records the request, marks the worker blocked and asks the run's orchestrator."""
    title = mask(" ".join(str(title or "").split()), MAX_TITLE) or "a tool call"
    reason = mask(" ".join(str(reason or "").split()), MAX_TITLE)
    cur = h.db.execute("INSERT INTO permissions (run_id, worker, orchestrator, project, card, title, reason, detail, "
                       "state, asked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                       (run["id"], run["name"], run["orchestrator"], run.get("project") or "", run.get("card") or "",
                        title, reason, mask(str(detail or ""), 2000), h._now()))
    perm_id = int(cur.lastrowid or 0)
    h.set_status(run["name"], "blocked", f"permission #{perm_id}: {title}")
    why = f" ({reason})" if reason else ""
    h.post(run["name"], f"#{perm_id} {run['name']} asks: {title}{why} — answer: asf-hub permit {perm_id} allow|deny",
           to=run["orchestrator"], project=run.get("project"), kind="question", ref=f"perm:{perm_id}")
    return get(h, perm_id)


def decide(h: Hub, perm_id: int, allow: bool, by: str) -> dict:
    """Allows or denies an open request, for the owner, a human session or the run's orchestrator only; a request
    already decided or gone is refused with who and when."""
    current = get(h, perm_id)
    by = check_name(by)
    if not (by == OWNER or by == current["orchestrator"] or (h.session(by) or {}).get("tool") == "human"):
        raise HubError(f"#{perm_id} is answered by the owner or the orchestrator {current['orchestrator']}, not {by}")
    state = "allowed" if allow else "denied"
    with h._tx() as db:
        changed = db.execute("UPDATE permissions SET state = ?, decided_by = ?, decided_at = ? "
                             "WHERE id = ? AND state = 'pending'", (state, by, h._now(), current["id"])).rowcount
        if changed:
            # In the same transaction, so two answers given at once cannot leave the worker on a stale state.
            left = db.execute("SELECT id, title FROM permissions WHERE run_id = ? AND state = 'pending' "
                              "ORDER BY id LIMIT 1", (current["run_id"],)).fetchone()
            worker_state, status = (("blocked", f"permission #{left['id']}: {left['title']}") if left
                                    else ("working", f"permission #{perm_id} {state} by {by}"))
            h._ensure(db, current["worker"])
            db.execute("UPDATE sessions SET state = ?, status = ?, status_at = ? WHERE name = ?",
                       (worker_state, status[:MAX_STATUS], h._now(), current["worker"]))
    if not changed:
        done = get(h, perm_id)
        who = f" by {done['decided_by']}" if done["decided_by"] else ""
        raise HubError(f"#{perm_id} already {done['state']}{who} at {local_time(done['decided_at'], '%H:%M')}")
    h.post(by, f"#{perm_id} {state} by {by}: {current['title']}", to=current["orchestrator"],
           project=current["project"], kind="event", ref=f"perm:{perm_id}")
    return get(h, perm_id)


def close(h: Hub, perm_id: int, why: str) -> None:
    """An open request whose worker ended: `gone`; a decided one stays as it is."""
    h.db.execute("UPDATE permissions SET state = 'gone', decided_by = ?, decided_at = ? "
                 "WHERE id = ? AND state = 'pending'", (why, h._now(), int(perm_id)))
