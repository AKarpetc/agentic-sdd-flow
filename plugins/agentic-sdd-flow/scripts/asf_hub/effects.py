"""Receipts of side effects: a worker's MR, comment or other write is recorded, and its repeat is refused.

An MR is keyed by its project and source branch, any other write by its exact arguments. A command counts only in
command position, so a grep or a commit message that mentions it is not an effect."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timedelta, timezone

from . import gate
from .redact import mask
from .store import Hub, HubError, local_time

MR_WORDS = {"mr", "merge", "pr", "pull"}
MR_CREATE = (("glab", "mr", "create"), ("gh", "pr", "create"))
COMMENTS = (("glab", "mr", "note"), ("glab", "mr", "comment"), ("glab", "issue", "note"), ("gh", "pr", "comment"),
            ("gh", "issue", "comment"))
REPO_FLAGS = ("-R", "--repo")
BRANCH_FLAGS = ("--source-branch", "-s", "--head", "-H")
PROJECT_FIELDS = ("project_id", "projectId", "project", "project_path", "path_with_namespace", "id")
REPO_FIELDS = ("repo", "repository", "repo_name")
BRANCH_FIELDS = ("source_branch", "sourceBranch", "head", "branch", "source")
SEGMENT_RE = re.compile(r"&&|\|\||;|\||\$\(|`|\n")
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")
GIT_TIMEOUT = 2
STARTED_WINDOW = timedelta(minutes=15)
CALL_REPEAT_AFTER = timedelta(hours=24)
NO_BRANCH = "no-branch"
UNCONFIRMED = "unconfirmed"
NOT_REPORTED = "Antigravity does not report how the call ended"
CHECK_TIMEOUT = 8.0
MR_LIST = {"glab": ("mr", "list", "--source-branch", "{branch}", "--all", "--output", "json"),
           "gh": ("pr", "list", "--head", "{branch}", "--state", "all", "--json", "url,state")}


def _digest(value: object) -> str:
    return hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _first(args: dict, fields: tuple[str, ...]) -> str:
    return next((str(args[f]) for f in fields if args.get(f) not in (None, "")), "")


def _git(cwd: str, *argv: str) -> str:
    try:
        out = subprocess.run(["git", "-C", cwd or ".", *argv], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def current_branch(cwd: str) -> str:
    """The checked-out branch in `cwd`, or "" when it cannot be read."""
    branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    return "" if branch == "HEAD" else branch


def normalize_remote(url: str) -> str:
    """host/path of a git remote: scheme, credentials and .git removed."""
    url = re.sub(r"^[a-z+]+://", "", url.strip())
    url = re.sub(r"^[^@/]+@", "", url)
    url = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", url)
    return re.sub(r"\.git$", "", url.rstrip("/"))


def repo_id(cwd: str) -> str:
    """The repository of `cwd` by its origin remote, so two checkouts of one repo share keys; else the folder."""
    remote = _git(cwd, "remote", "get-url", "origin")
    return normalize_remote(remote) if remote else cwd


def _flag(tokens: list[str], names: tuple[str, ...]) -> str:
    for i, token in enumerate(tokens):
        if token in names and i + 1 < len(tokens):
            return tokens[i + 1]
        for name in names:
            if name.startswith("--") and token.startswith(name + "="):
                return token.split("=", 1)[1]
            if len(name) == 2 and token.startswith(name) and len(token) > 2:
                return token[3:] if token[2] == "=" else token[2:]
    return ""


def _head(tokens: list[str]) -> tuple[str, ...]:
    """The command and its subcommand, past a repo option that gh and glab take before the subcommand."""
    rest = tokens[1:]
    if tokens[0] in ("gh", "glab"):
        while rest and (rest[0] in REPO_FLAGS or rest[0].startswith(("--repo=", "-R"))):
            rest = rest[2:] if rest[0] in REPO_FLAGS else rest[1:]
    return (tokens[0], *rest[:2])


def _mr(repo: str, branch: str, tool: str) -> dict:
    return {"key": f"mr-create:{repo}:{branch}", "kind": "mr-create", "target": f"{repo} {branch}", "tool": tool}


def _command(command: str, cwd: str) -> dict | None:
    here = cwd
    for piece in SEGMENT_RE.split(command):
        try:
            tokens = shlex.split(piece)
        except ValueError:
            tokens = piece.split()
        if tokens[:1] == ["env"]:
            tokens = tokens[1:]
        while tokens and ASSIGNMENT_RE.match(tokens[0]):
            tokens = tokens[1:]
        if not tokens:
            continue
        if tokens[0] == "cd" and len(tokens) > 1:
            here = tokens[1] if os.path.isabs(tokens[1]) else os.path.join(here, tokens[1])
            continue
        head = _head(tokens)
        if head in MR_CREATE:
            repo_flag = _flag(tokens, REPO_FLAGS)
            branch = _flag(tokens, BRANCH_FLAGS) or current_branch(here)
            effect = _mr(repo_flag or repo_id(here), branch or NO_BRANCH, "cli")
            if branch and ":" not in branch:
                effect["check"] = {"cli": tokens[0], "repo": repo_flag, "branch": branch, "cwd": here}
            return effect
        if head in COMMENTS:
            repo = _flag(tokens, REPO_FLAGS) or repo_id(here)
            return {"key": f"call:cli:{_digest([repo, tokens])}", "kind": "call", "target": " ".join(tokens)[:200],
                    "tool": "cli"}
    return None


def _mcp(server: str, name: str, args: dict) -> dict | None:
    if server in gate.OWN_SERVERS:
        return None
    words = gate.tool_words(name)
    if not gate.is_write_tool(words, gate.DEFAULT_ASK["tools"]):
        return None
    tool = f"{server}/{name}"
    if "create" in words.split() and MR_WORDS & set(words.split()):
        owner, repo = str(args.get("owner") or ""), _first(args, REPO_FIELDS)
        project = f"{owner}/{repo}" if owner and repo else _first(args, PROJECT_FIELDS) or repo or tool
        return _mr(project, _first(args, BRANCH_FIELDS) or NO_BRANCH, tool)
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
        return _mcp(str(args.get("ServerName") or ""), str(args.get("ToolName") or ""),
                    inner if isinstance(inner, dict) else {})
    return None


def get(h: Hub, key: str) -> dict | None:
    row = h.db.execute("SELECT * FROM effects WHERE key = ?", (key,)).fetchone()
    return dict(row) if row else None


def _age(h: Hub, iso: str | None) -> timedelta:
    try:
        then = datetime.fromisoformat(str(iso))
    except ValueError:
        return timedelta.max
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return h.clock() - then


def _blocking(h: Hub, row: dict | None) -> dict | None:
    """The refusal a recorded effect gives a new call: a done one (a comment only for a day), a fresh started one."""
    if not row:
        return None
    if row["state"] == "done" and (row["kind"] != "call" or _age(h, row["finished_at"]) < CALL_REPEAT_AFTER):
        return {"decision": "duplicate", "effect": row}
    if row["state"] in ("started", UNCONFIRMED) and _age(h, row["started_at"]) < STARTED_WINDOW:
        return {"decision": "unknown", "effect": row}
    return None


def find_mr(check_: dict) -> tuple[str, str]:
    """The MRs or PRs from the branch: ("open", link), ("merged", link) when only merged ones are left, ("none", "")
    when there are none or only closed ones, ("failed", why) when the check could not run."""
    cli = check_["cli"]
    argv = [cli, *(a.format(branch=check_["branch"]) for a in MR_LIST[cli])]
    if check_.get("repo"):
        argv += ["-R", check_["repo"]]
    try:
        out = subprocess.run(argv, cwd=check_.get("cwd") or None, capture_output=True, text=True,
                             timeout=CHECK_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "failed", mask(f"{cli}: {exc}")
    if out.returncode != 0:
        return "failed", mask(f"{cli} exited {out.returncode}: " + " ".join((out.stderr or out.stdout).split()))
    try:
        items = json.loads((out.stdout or "").strip() or "[]")
    except ValueError:
        return "failed", f"{cli}: output is not JSON"
    if not isinstance(items, (list, type(None))):
        return "failed", f"{cli}: output is not a list"
    found = {"open": "", "merged": ""}
    for item in items or []:
        state = str(item.get("state") or "").lower() if isinstance(item, dict) else ""
        if state == "closed":
            continue
        link = str(item.get("web_url") or item.get("url") or "") if isinstance(item, dict) else ""
        if not link:
            return "failed", f"{cli}: an MR without a link"
        kind = "merged" if state == "merged" else "open"
        found[kind] = found[kind] or link
    if found["open"]:
        return "open", found["open"]
    return ("merged", found["merged"]) if found["merged"] else ("none", "")


def check(h: Hub, effect: dict) -> dict | None:
    """The refusal for this call, or None when it may run. A receipt Antigravity left unconfirmed is checked: a CLI
    MR against the forge (open: recorded done and refused; none: may run), anything else goes to the owner."""
    row = get(h, effect["key"])
    if not row or row["state"] != UNCONFIRMED:
        return _blocking(h, row)
    if row["kind"] == "call" and _age(h, row["finished_at"]) >= CALL_REPEAT_AFTER:
        return None
    if row["kind"] != "mr-create" or not effect.get("check"):
        return {"decision": "ask", "effect": row, "why": ""}
    found, detail = find_mr(effect["check"])
    if found == "none":
        return None
    if found == "failed":
        return {"decision": "ask", "effect": row, "why": f"Checking for the MR failed: {detail}."}
    if found == "merged":
        return {"decision": "ask", "effect": row,
                "why": f"Only a merged MR from this branch was found: {detail}; allow it for new work only."}
    done = h.db.execute("UPDATE effects SET state = 'done', result = ?, finished_at = ? WHERE key = ? AND state = ?",
                        (detail, h._now(), row["key"], UNCONFIRMED)).rowcount
    current = get(h, row["key"]) if done else None
    return {"decision": "duplicate", "effect": current or {**row, "state": "done", "result": detail}}


def begin(h: Hub, effect: dict, session: str, call_id: str | None = None) -> dict:
    """`proceed` and the call is recorded as started; `duplicate` or `unknown` (see _blocking) otherwise."""
    with h._tx() as db:
        row = db.execute("SELECT * FROM effects WHERE key = ?", (effect["key"],)).fetchone()
        refusal = _blocking(h, dict(row) if row else None)
        if refusal:
            return refusal
        db.execute("INSERT INTO effects (key, kind, target, tool, state, result, session, started_at, call_id) "
                   "VALUES (?, ?, ?, ?, 'started', '', ?, ?, ?) ON CONFLICT(key) DO UPDATE SET state = 'started', "
                   "result = '', session = excluded.session, started_at = excluded.started_at, finished_at = NULL, "
                   "call_id = excluded.call_id",
                   (effect["key"], effect["kind"], effect["target"][:200], effect["tool"], session, h._now(),
                    call_id or None))
    return {"decision": "proceed", "effect": get(h, effect["key"])}


def _result(ok: bool, output: str) -> str:
    found = URL_RE.search(output or "") if ok else None
    return found.group(0) if found else " ".join(str(output or "").split())[:200]


NO_LINK = "exited 0 without a link: a failure inside a pipeline looks the same"


def _row(h: Hub, key: str | None, call_id: str | None) -> dict | None:
    for column, value in (("call_id", call_id), ("key", key)):
        row = h.db.execute(f"SELECT * FROM effects WHERE {column} = ? AND state = 'started'",  # noqa: S608
                           (value,)).fetchone() if value else None
        if row:
            return dict(row)
    return None


def finish(h: Hub, key: str | None, ok: bool, output: str, call_id: str | None = None) -> None:
    """A started call ends `done` with the first link of its output, or `failed`; found by its call id first.

    A command that exits 0 without a link stays started: its repeat asks for a check of the target for STARTED_WINDOW,
    then may run again."""
    if ok and not URL_RE.search(output or ""):
        row = _row(h, key, call_id)
        if row and row["tool"] == "cli":
            h.db.execute("UPDATE effects SET result = ? WHERE key = ?", (NO_LINK, row["key"]))
            return
    values = ("done" if ok else "failed", _result(ok, output), h._now())
    if call_id and h.db.execute("UPDATE effects SET state = ?, result = ?, finished_at = ? "
                                "WHERE call_id = ? AND state = 'started'", (*values, call_id)).rowcount:
        return
    if key:
        h.db.execute("UPDATE effects SET state = ?, result = ?, finished_at = ? WHERE key = ? AND state = 'started'",
                     (*values, key))


def record(h: Hub, effect: dict, session: str, ok: bool, output: str, confirmed: bool = True) -> None:
    """A call that has already run, recorded at once (Antigravity reports a write only after the owner allowed it);
    without a result it is `unconfirmed`, and a failure (a denied repeat among them) keeps an earlier receipt."""
    now = h._now()
    state = "failed" if not ok else "done" if confirmed else UNCONFIRMED
    result = _result(ok, output) if confirmed or not ok else NOT_REPORTED
    h.db.execute("INSERT INTO effects (key, kind, target, tool, state, result, session, started_at, finished_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET state = excluded.state, "
                 "result = excluded.result, session = excluded.session, started_at = excluded.started_at, "
                 "finished_at = excluded.finished_at WHERE (excluded.state != 'failed' OR effects.state = 'failed') "
                 "AND NOT (excluded.state = 'unconfirmed' AND effects.state = 'done' AND effects.kind != 'call')",
                 (effect["key"], effect["kind"], effect["target"][:200], effect["tool"], state, result, session,
                  now, now))


def resolve(h: Hub, key: str, outcome: str, by: str, result: str = "") -> dict | None:
    """After checking the target by hand: `done` keeps the receipt, `absent` forgets the call so it may run.

    Only the orchestrator or the owner may: a worker that could clear its own receipt would not be guarded."""
    if h.db.execute("SELECT 1 FROM runs WHERE name = ? LIMIT 1", (by,)).fetchone():
        raise HubError(f"{by} is a worker: ask your orchestrator or the owner to check {key} and resolve it")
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
        text = (f"already done at {when} by {e['session']}: {e['result'] or 'no result recorded'} ({e['key']}). "
                "Do not repeat it; use the existing one.")
        if e["kind"] == "mr-create":
            text += (" If that MR was closed and a new one is needed, ask your orchestrator or the owner to run "
                     f"asf-hub effect resolve {e['key']} absent.")
        return text
    if out["decision"] == "ask":
        check_ = f" {out['why']}" if out.get("why") else ""
        return (f"may have run at {local_time(e['started_at'], '%H:%M')} by {e['session']}, not confirmed: "
                f"{e['result'] or NOT_REPORTED} ({e['key']}).{check_} Allow it again only if the target does not "
                "have it yet.")
    why = f" — {e['result']}" if e["result"] else ""
    return (f"started at {local_time(e['started_at'], '%H:%M')} by {e['session']}, outcome unknown{why} ({e['key']}). "
            "Do not retry: ask your orchestrator or the owner to check the target and run "
            f"asf-hub effect resolve {e['key']} done|absent.")


def listing(h: Hub, limit: int = 50) -> list[dict]:
    return [dict(r) for r in h.db.execute("SELECT * FROM effects ORDER BY started_at DESC LIMIT ?", (int(limit),))]
