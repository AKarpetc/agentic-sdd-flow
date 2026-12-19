#!/usr/bin/env python3
"""The mark that names a run's language packs: `.superpowers/sdd/active-pack.json` in the main checkout."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone

MARK_REL = ".superpowers/sdd/active-pack.json"
STALE_AFTER = timedelta(hours=6)
FUTURE_SKEW = timedelta(hours=1)
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def main_checkout(project_dir: str) -> str:
    """The worktree root that holds the common git dir, so every worktree of a run shares one mark."""
    fallback = os.path.abspath(project_dir)
    try:
        result = subprocess.run(["git", "-C", project_dir, "rev-parse", "--git-common-dir"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return fallback
    common = result.stdout.strip()
    if result.returncode != 0 or not common:
        return fallback
    common = os.path.realpath(os.path.join(project_dir, common))
    if os.path.basename(common) != ".git":
        return fallback
    return os.path.dirname(common)


def mark_path(project_dir: str) -> str:
    return os.path.join(main_checkout(project_dir), *MARK_REL.split("/"))


def _utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _load(path: str) -> dict | None:
    """The mark at `path` regardless of age; None when absent, unreadable or malformed."""
    try:
        with open(path, encoding="utf-8") as handle:
            mark = json.load(handle)
        if not isinstance(mark, dict):
            return None
        if not isinstance(mark.get("runId"), str) or not mark["runId"]:
            return None
        if not _is_str_list(mark.get("packs")) or not _is_str_list(mark.get("files")):
            return None
        datetime.strptime(mark.get("updatedAt"), TIME_FORMAT)
    except (OSError, ValueError, TypeError):
        return None
    return mark


def read(project_dir: str, now: datetime | None = None) -> dict | None:
    """The fresh mark; None when absent, unreadable, malformed, older than STALE_AFTER or dated beyond FUTURE_SKEW."""
    try:
        mark = _load(mark_path(project_dir))
    except (OSError, ValueError):
        return None
    if mark is None:
        return None
    updated = datetime.strptime(mark["updatedAt"], TIME_FORMAT).replace(tzinfo=timezone.utc)
    age = _utc(now) - updated
    if age > STALE_AFTER or -age > FUTURE_SKEW:
        return None
    return mark


def write(project_dir: str, run_id: str, packs: list[str], files: list[str],
          now: datetime | None = None) -> dict:
    """Write the mark atomically, keeping `startedAt` when the same run writes again."""
    path = mark_path(project_dir)
    stamp = _utc(now).strftime(TIME_FORMAT)
    previous = _load(path)
    started = stamp
    if previous is not None and previous["runId"] == run_id and isinstance(previous.get("startedAt"), str):
        started = previous["startedAt"]
    mark = {"runId": run_id, "packs": list(packs), "files": list(files),
            "startedAt": started, "updatedAt": stamp}
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".active-pack.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(mark, handle, indent=2)
            handle.write("\n")
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise
    return mark


def clear(project_dir: str, run_id: str | None = None) -> bool:
    """Remove the mark when `run_id` is None or names its run; True when a file was removed."""
    path = mark_path(project_dir)
    if not os.path.isfile(path):
        return False
    if run_id is not None:
        mark = _load(path)
        if mark is None or mark["runId"] != run_id:
            return False
    try:
        os.remove(path)
    except FileNotFoundError:
        return False
    return True


def names_pack(mark: dict | None, pack: str) -> bool | None:
    """Whether the mark names `pack`; None without a mark or with no packs: callers keep their unmarked behaviour."""
    if mark is None or not mark.get("packs"):
        return None
    return pack in mark.get("packs", [])
