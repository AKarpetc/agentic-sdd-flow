#!/usr/bin/env python3
"""Repository map cache: the repository part of an sdd context pack, kept outside the repository by commit.

`save` stores the span between the repo-map markers of a context pack with the files it was built from; `find`
prints the newest map whose commit is an ancestor of HEAD: fresh when none of its sources changed since, stale with
the changed ones otherwise, none without a usable map. A map of another core version is never reused."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BEGIN, END = "<!-- repo-map:begin -->", "<!-- repo-map:end -->"
GIT_TIMEOUT = 10
CORE_ROOT = Path(__file__).resolve().parents[1]


def maps_dir() -> Path:
    return Path(os.environ.get("ASF_MAP_DIR") or Path.home() / ".agentic-sdd-flow" / "maps")


def format_version() -> str:
    """The core plugin's version, so a map written by another release is rebuilt."""
    if os.environ.get("ASF_MAP_FORMAT"):
        return os.environ["ASF_MAP_FORMAT"]
    try:
        return str(json.loads((CORE_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return "unknown"


def git(cwd: Path, *argv: str) -> tuple[int, str]:
    try:
        out = subprocess.run(["git", "-C", str(cwd), *argv], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return out.returncode, out.stdout.strip()


def repo_key(project: Path) -> str:
    """The repository's first root commit: the same for every clone and worktree of it."""
    code, roots = git(project, "rev-list", "--max-parents=0", "HEAD")
    return roots.splitlines()[0] if code == 0 and roots else ""


def save(project: Path, pack: Path, sources: list[str]) -> dict:
    text = pack.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text.split(BEGIN, 1)[1]:
        raise ValueError(f"{pack} has no {BEGIN} … {END} span to save")
    body = text.split(BEGIN, 1)[1].split(END, 1)[0].strip("\n")
    key, (code, head) = repo_key(project), git(project, "rev-parse", "HEAD")
    if not key or code != 0:
        raise ValueError(f"{project} is not a git repository with commits")
    folder = maps_dir() / key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{head}.md").write_text(body + "\n", encoding="utf-8")
    meta = {"sha": head, "format": format_version(), "sources": sorted(set(sources)),
            "savedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (folder / f"{head}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return {"status": "saved", "sha": head, "path": str(folder / f"{head}.md")}


def find(project: Path) -> dict:
    key = repo_key(project)
    folder = maps_dir() / key
    if not key or not folder.is_dir():
        return {"status": "none"}
    best: tuple[int, dict] | None = None
    for meta_path in folder.glob("*.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("format") != format_version() or not (folder / f"{meta.get('sha')}.md").is_file():
            continue
        if git(project, "merge-base", "--is-ancestor", str(meta["sha"]), "HEAD")[0] != 0:
            continue
        code, when = git(project, "log", "-1", "--format=%ct", str(meta["sha"]))
        stamp = int(when) if code == 0 and when.isdigit() else 0
        if best is None or stamp > best[0]:
            best = (stamp, meta)
    if best is None:
        return {"status": "none"}
    meta = best[1]
    code, diff = git(project, "diff", "--name-only", str(meta["sha"]))
    changed = sorted(set(diff.splitlines()) & set(meta.get("sources") or [])) if code == 0 else ["(git diff failed)"]
    return {"status": "stale" if changed else "fresh", "sha": meta["sha"], "path": str(folder / f"{meta['sha']}.md"),
            "sources": meta.get("sources") or [], "changed": changed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("save", help="save the repo-map span of a context pack under HEAD")
    s.add_argument("--pack", required=True)
    s.add_argument("--sources", nargs="+", required=True, help="files the span was built from, relative to the root")
    f = sub.add_parser("find", help="the reusable map for HEAD: fresh, stale or none")
    for p in (s, f):
        p.add_argument("--project-dir", default=".")
    args = parser.parse_args(argv)
    project = Path(args.project_dir).resolve()
    try:
        out = save(project, Path(args.pack), args.sources) if args.action == "save" else find(project)
    except (OSError, ValueError) as exc:
        print(f"map-cache: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
