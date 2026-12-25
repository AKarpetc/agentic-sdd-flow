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


def _place(url: str) -> str:
    """host/owner/name of a repository address in any spelling."""
    _, scheme, rest = url.strip().partition("://")
    text = rest if scheme else url.strip()
    head, _, path = text.partition("/")
    text = f"{head.rsplit('@', 1)[-1]}/{path}" if path else text.rsplit("@", 1)[-1]
    text = PORT_RE.sub(r"\1/", text) if scheme else text  # git@host:12345/name has a folder there, no port
    return text.replace(":", "/", 1).rstrip("/").removesuffix(".git")


def address(url: str) -> str:
    """What two addresses of one repository have in common, in lower case."""
    return _place(url).lower()


def public(url: str) -> str:
    """The address without the user and password of an http(s) one."""
    return re.sub(r"^(https?://)[^/]*@", r"\1", url.strip())


def over_https(url: str) -> str:
    """The https spelling of an ssh address."""
    return f"https://{_place(url)}.git"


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


def by_origin(roots: tuple[Path, ...], wanted: dict[str, str]) -> dict[str, list[Path]]:
    """The clones of every wanted project by the address of their origin; one named like the project stands alone."""
    found: dict[str, list[Path]] = {}
    for root in roots if wanted else ():
        for repo in _repositories(root):
            repos = found.setdefault(address(origin(repo)), [])
            if repo not in repos:  # roots may lie inside each other
                repos.append(repo)
    out = {}
    for project, key in wanted.items():
        repos = found.get(key, []) if key else []
        named = [repo for repo in repos if repo.name == project]
        if repos:
            out[project] = named if len(named) == 1 else repos
    return out
