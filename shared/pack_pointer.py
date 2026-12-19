#!/usr/bin/env python3
"""The session's pointer to a language pack's contract and the once-per-session marker of its full insert."""

from __future__ import annotations

import contextlib
import fnmatch
import os
import re

WRITE_TOOLS = ("Write", "Edit", "MultiEdit")
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def pointer(manifest: dict, contract: str) -> str:
    """The short block the session gets instead of the contract."""
    name = manifest["name"]
    return ('<asf-pack-pointer name="%s" version="%s">\n'
            "Before changing files of this pack by any means, including Bash, read the contract: %s\n"
            "The full %s rules contract is also inserted on the first edit of a file matching the pack's "
            "sourceGlobs or on a call of its entry skill.\n"
            "Entry skill: /%s\n"
            "</asf-pack-pointer>" % (name, manifest.get("version", ""), contract, name, manifest["entrySkill"]))


def covers(manifest: dict, path: str, project_dir: str) -> bool:
    """Whether a `sourceGlobs` pattern matches `path`; `**/` also matches a top-level file."""
    if os.path.isabs(path):
        relative = os.path.relpath(path, project_dir)
        path = path.lstrip("/") if relative.startswith("..") else relative
    path = path.replace(os.sep, "/")
    for pattern in manifest.get("sourceGlobs") or []:
        if fnmatch.fnmatch(path, pattern) or (pattern.startswith("**/") and fnmatch.fnmatch(path, pattern[3:])):
            return True
    return False


def wants_contract(payload: dict, manifest: dict, project_dir: str) -> bool:
    """A session write to one of the pack's files, or a call of its entry skill."""
    if payload.get("agent_id"):
        return False
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return False
    if tool in WRITE_TOOLS:
        path = tool_input.get("file_path")
        return isinstance(path, str) and bool(path) and covers(manifest, path, project_dir)
    if tool == "Skill":
        skill = tool_input.get("skill")
        return isinstance(skill, str) and skill.lstrip("/") == manifest.get("entrySkill")
    return False


def marker_path(session_id: str, pack: str) -> str:
    if not SESSION_ID.match(session_id):
        raise ValueError("session id %r is not a plain name" % session_id)
    state = os.environ.get("ASF_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".agentic-sdd-flow", "state")
    return os.path.join(state, session_id, pack + ".contract")


def already_claimed(payload: dict, pack: str) -> bool:
    """Whether the session already carries the pack's full contract; never without a session id."""
    session_id = payload.get("session_id")
    if not session_id:
        return False
    return os.path.exists(marker_path(session_id, pack))


def release(payload: dict, pack: str) -> None:
    """Remove the session's marker so the next write inserts the contract again."""
    session_id = payload.get("session_id")
    if not session_id:
        return
    # The hook must exit 0 even when the marker cannot be removed.
    with contextlib.suppress(OSError, ValueError):
        os.remove(marker_path(session_id, pack))


def claim(payload: dict, pack: str) -> bool:
    """True when this call inserts the contract: always without a session id, else only on the first claim."""
    session_id = payload.get("session_id")
    if not session_id:
        return True
    path = marker_path(session_id, pack)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8"):
            pass
    except FileExistsError:
        return False
    return True


def sync_marker(payload: dict, pack: str, inserted: bool) -> None:
    """At session start: the marker exists exactly when the session already carries the full contract."""
    session_id = payload.get("session_id")
    if not session_id:
        return
    path = marker_path(session_id, pack)
    if inserted:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
    elif os.path.exists(path):
        os.remove(path)


def session_text(payload: dict, manifest: dict, contract: str, block: str, notes: str, marked: bool) -> str:
    """The full block when a fresh mark names the pack, else the pointer followed by the toolchain notes."""
    if marked:
        try:
            sync_marker(payload, manifest["name"], True)
        except (OSError, ValueError):
            pass
        return block
    try:
        sync_marker(payload, manifest["name"], False)
    except (OSError, ValueError):
        pass
    notes = notes.strip("\n")
    return pointer(manifest, contract) + ("\n" + notes if notes else "")
