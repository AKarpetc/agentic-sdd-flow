"""Finds the clones under a machine's folders: by folder name here, by the address of `origin` elsewhere."""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

DEPTH = 3
TIMEOUT = 10
PORT_RE = re.compile(r"^([^/:]+):\d+/")


def address(url: str) -> str:
    """host/owner/name in lower case, the same for https, ssh and the short git@host:path spelling."""
    text = url.strip()
    text = text.split("://", 1)[1] if "://" in text else text
    head, _, path = text.partition("/")
    text = f"{head.rsplit('@', 1)[-1]}/{path}" if path else text.rsplit("@", 1)[-1]
    text = PORT_RE.sub(r"\1/", text).replace(":", "/")
    return text.rstrip("/").removesuffix(".git").lower()


def origin(repo: Path) -> str:
    """The url of `origin`; empty without one."""
    try:
        out = subprocess.run(["git", "-C", str(repo), "config", "--get", "remote.origin.url"], capture_output=True,
                             text=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip()


def _repositories(root: Path, depth: int = DEPTH) -> Iterator[Path]:
    """The clones below the folder, worktrees aside; what lies inside a clone is not looked at."""
    try:
        entries = sorted((e for e in os.scandir(root) if e.is_dir(follow_symlinks=False)
                          and not e.name.startswith(".")), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        path = Path(entry.path)
        if (path / ".git").is_dir():
            yield path
        elif depth > 1 and not (path / ".git").exists():
            yield from _repositories(path, depth - 1)


def by_name(roots: tuple[Path, ...]) -> dict[str, Path]:
    """Every clone by its folder name; a name met twice is left out."""
    found: dict[str, list[Path]] = {}
    for root in roots:
        for repo in _repositories(root):
            found.setdefault(repo.name, []).append(repo)
    return {name: repos[0] for name, repos in found.items() if len(set(repos)) == 1}


def by_origin(roots: tuple[Path, ...], wanted: dict[str, str]) -> dict[str, Path]:
    """The clone of every wanted project by the address of its origin; the first one found counts."""
    found: dict[str, Path] = {}
    for root in roots if wanted else ():
        for repo in _repositories(root):
            found.setdefault(address(origin(repo)), repo)
    return {project: found[key] for project, key in wanted.items() if key and key in found}
