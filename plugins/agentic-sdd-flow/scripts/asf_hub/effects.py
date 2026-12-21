"""Receipts of side effects: a worker's MR, comment or other write is recorded, and its repeat is refused.

A call is keyed before it runs: an MR by its project and source branch, any other write by its exact arguments."""
from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess

from . import gate
from .store import Hub, HubError, local_time

MR_WORDS = {"mr", "merge", "pr", "pull"}
MR_CLI = re.compile(r"\b(?:glab\s+mr\s+create|gh\s+pr\s+create)\b")
COMMENT_CLI = re.compile(r"\b(?:glab\s+(?:mr|issue)\s+(?:note|comment)|gh\s+(?:pr|issue)\s+comment)\b")
BRANCH_FLAGS = ("--source-branch", "-s", "--head", "-H")
PROJECT_FIELDS = ("project_id", "projectId", "project", "repo", "repository", "repo_name")
BRANCH_FIELDS = ("source_branch", "sourceBranch", "head", "branch", "source")
URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")
GIT_TIMEOUT = 5


def _digest(value: object) -> str:
    return hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _first(args: dict, fields: tuple[str, ...]) -> str:
    return next((str(args[f]) for f in fields if args.get(f) not in (None, "")), "")


def current_branch(cwd: str) -> str:
    """The checked-out branch in `cwd`, or "" when it cannot be read."""
    try:
        out = subprocess.run(["git", "-C", cwd or ".", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True,
                             text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() != "HEAD" else ""


def _command(command: str, cwd: str) -> dict | None:
    if MR_CLI.search(command):
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        branch = next((tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t in BRANCH_FLAGS), "")
        branch = branch or current_branch(cwd)
        if branch:
            return {"key": f"mr-create:{cwd}:{branch}", "kind": "mr-create", "target": f"{cwd} {branch}",
                    "tool": "cli"}
    if MR_CLI.search(command) or COMMENT_CLI.search(command):
        return {"key": f"call:cli:{_digest(' '.join(command.split()))}", "kind": "call", "target": command[:200],
                "tool": "cli"}
    return None


def _mcp(server: str, name: str, args: dict) -> dict | None:
    if server == gate.OWN_SERVER:
        return None
    words = gate.tool_words(name)
    if not gate.is_write_tool(words, gate.DEFAULT_ASK["tools"]):
        return None
    tool = f"{server}/{name}"
    if "create" in words.split() and MR_WORDS & set(words.split()):
        project, branch = _first(args, PROJECT_FIELDS), _first(args, BRANCH_FIELDS)
        if project and branch:
            return {"key": f"mr-create:{project}:{branch}", "kind": "mr-create", "target": f"{project} {branch}",
                    "tool": tool}
    return {"key": f"call:{tool}:{_digest(args)}", "kind": "call", "target": tool, "tool": tool}


def classify(tool: str, args: dict, cwd: str = "") -> dict | None:
    """The effect a Claude Code tool call would have, or None for a call that writes nothing outside."""
    args = args if isinstance(args, dict) else {}
    if tool == "Bash":
        return _command(str(args.get("command") or ""), cwd)
    if tool.startswith("mcp__") and tool.count("__") >= 2:
        _, server, name = tool.split("__", 2)
        return _mcp(server, name, args)
    return None


def classify_agy(call: dict, cwd: str = "") -> dict | None:
    """The same for an Antigravity tool call as its hooks see it."""
    args = call.get("args")
    if not isinstance(args, dict):
        args = {}
    if call.get("name") == "run_command":
        return _command(str(args.get("CommandLine") or ""), cwd)
    if call.get("name") == "call_mcp_tool":
        inner = args.get("Arguments")
        if not isinstance(inner, dict):
            inner = {}
        return _mcp(str(args.get("ServerName") or ""), str(args.get("ToolName") or ""), inner)
    return None


def get(h: Hub, key: str) -> dict | None:
    row = h.db.execute("SELECT * FROM effects WHERE key = ?", (key,)).fetchone()
    return dict(row) if row else None


def begin(h: Hub, effect: dict, session: str) -> dict:
    """`proceed` and the call is recorded as started; `duplicate` when it is done; `unknown` when it never finished."""
    with h._tx() as db:
        row = db.execute("SELECT * FROM effects WHERE key = ?", (effect["key"],)).fetchone()
        if row and row["state"] in ("done", "started"):
            return {"decision": "duplicate" if row["state"] == "done" else "unknown", "effect": dict(row)}
        db.execute("INSERT INTO effects (key, kind, target, tool, state, result, session, started_at) "
                   "VALUES (?, ?, ?, ?, 'started', '', ?, ?) ON CONFLICT(key) DO UPDATE SET state = 'started', "
                   "result = '', session = excluded.session, started_at = excluded.started_at, finished_at = NULL",
                   (effect["key"], effect["kind"], effect["target"][:200], effect["tool"], session, h._now()))
    return {"decision": "proceed", "effect": get(h, effect["key"])}


def finish(h: Hub, key: str, ok: bool, output: str) -> None:
    """A started call ends `done` with the first link of its output, or `failed`."""
    found = URL_RE.search(output or "") if ok else None
    result = found.group(0) if found else " ".join(str(output or "").split())[:200]
    h.db.execute("UPDATE effects SET state = ?, result = ?, finished_at = ? WHERE key = ? AND state = 'started'",
                 ("done" if ok else "failed", result, h._now(), key))


def resolve(h: Hub, key: str, outcome: str, by: str, result: str = "") -> dict | None:
    """After checking the target by hand: `done` keeps the receipt, `absent` forgets the call so it may run."""
    if not get(h, key):
        raise HubError(f"no effect {key}: list them with asf-hub effects")
    if outcome == "absent":
        h.db.execute("DELETE FROM effects WHERE key = ?", (key,))
        return None
    h.db.execute("UPDATE effects SET state = 'done', result = COALESCE(NULLIF(?, ''), result), session = ?, "
                 "finished_at = ? WHERE key = ?", (result, by, h._now(), key))
    return get(h, key)


def reason(out: dict) -> str:
    """Why the call is refused, for the model."""
    e = out["effect"]
    if out["decision"] == "duplicate":
        when = local_time(e["finished_at"] or e["started_at"], "%H:%M")
        return (f"already done at {when} by {e['session']}: {e['result'] or 'no result recorded'} ({e['key']}). "
                "Do not repeat it; use the existing one.")
    return (f"started at {local_time(e['started_at'], '%H:%M')} by {e['session']}, outcome unknown ({e['key']}). "
            f"Check the target first, then run: asf-hub effect resolve {e['key']} done|absent --as <your session>.")


def listing(h: Hub, limit: int = 50) -> list[dict]:
    return [dict(r) for r in h.db.execute("SELECT * FROM effects ORDER BY started_at DESC LIMIT ?", (int(limit),))]
