#!/usr/bin/env python3
"""Repository map cache: the repository part of an sdd context pack, kept outside the repository by commit.

`save` stores the span between the repo-map markers of a context pack with the files it was built from; `find`
prints the map of the closest ancestor of HEAD: fresh when none of its sources changed since and no manifest or rule
file came or went, stale with those files otherwise, none without a usable map. A map of another core version is never
reused, and a tree with uncommitted changes is not saved."""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BEGIN, END = "<!-- repo-map:begin -->", "<!-- repo-map:end -->"
GIT_TIMEOUT = 10
RUN_FOLDER = ".superpowers"
SHA_RE = re.compile(r"[0-9a-f]{40,64}")
# In lower case: tools take NuGet.Config and nuget.config, Makefile and makefile alike.
MANIFESTS = ("*.sln", "*.slnx", "*.*proj", "directory.*.props", "directory.*.targets", "global.json", "nuget.config",
             "package.json", "tsconfig.json", "pnpm-workspace.yaml", "pyproject.toml", "setup.py", "setup.cfg",
             "requirements*.txt", "pipfile", "tox.ini", "pytest.ini", "package.swift", "project.yml", "go.mod",
             "cargo.toml", "makefile")
RULE_FILES = ("*/.claude/rules/*.md", "*/CLAUDE.md", "*/AGENTS.md")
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
        out = subprocess.run(["git", "-C", str(cwd), "-c", "core.quotepath=false", *argv], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return out.returncode, out.stdout.rstrip()


def project_folder(project: Path) -> Path | None:
    """The project's maps: by the repository's first root commit, the same for every clone and worktree of it, and
    the project's path inside it."""
    code, roots = git(project, "rev-list", "--max-parents=0", "HEAD")
    if code != 0 or not roots:
        return None
    prefix = git(project, "rev-parse", "--show-prefix")[1].strip("/")
    return maps_dir() / roots.splitlines()[0] / (prefix.replace("%", "%25").replace("/", "%2F") or "_root")


def untracked(project: Path) -> list[str]:
    """Untracked files of the whole repository, relative to its root, without the run's own folder."""
    root = git(project, "rev-parse", "--show-toplevel")[1] or str(project)
    names = git(Path(root), "ls-files", "--others", "--exclude-standard")[1].splitlines()
    return [n for n in names if RUN_FOLDER not in n.split("/")]


def is_dirty(project: Path) -> bool:
    return git(project, "diff", "--quiet", "HEAD")[0] != 0 or bool(untracked(project))


def shapes_map(path: str) -> bool:
    """True for a file whose appearance or removal changes the map: a manifest or a repository rule file."""
    return any(fnmatch.fnmatchcase(posixpath.basename(path).lower(), m) for m in MANIFESTS) or \
        any(fnmatch.fnmatch("/" + path, m) for m in RULE_FILES)


def tracked_sources(project: Path, sources: list[str]) -> list[str]:
    """The sources as git names them; a folder, a glob, an absolute path or an untracked file would never count as
    changed, so it is an error."""
    names = sorted({posixpath.normpath(s) for s in sources})
    root = git(project, "rev-parse", "--show-toplevel")[1]
    tracked = set(git(Path(root), "ls-files")[1].splitlines())
    bad = [n for n in names if n not in tracked]
    if bad:
        raise ValueError(f"not a tracked file of the repository: {', '.join(bad)}; name each source file by its path "
                         "from the repository root")
    return names


def changed_since(project: Path, sha: str, sources: list[str]) -> list[str]:
    """Sources that differ from the commit, and manifests or rule files added or removed since."""
    code, diff = git(project, "diff", "--name-status", "--no-renames", sha)
    if code != 0:
        return ["(git diff failed)"]
    rows = [line.split("\t", 1) for line in diff.splitlines() if "\t" in line]
    changed = {path for status, path in rows if path in sources or (status in ("A", "D") and shapes_map(path))}
    return sorted(changed | {path for path in untracked(project) if shapes_map(path)})


def save(project: Path, pack: Path, sources: list[str]) -> dict:
    text = pack.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text.split(BEGIN, 1)[1]:
        raise ValueError(f"{pack} has no {BEGIN} … {END} span to save")
    body = text.split(BEGIN, 1)[1].split(END, 1)[0].strip("\n")
    folder, (code, head) = project_folder(project), git(project, "rev-parse", "HEAD")
    if folder is None or code != 0:
        raise ValueError(f"{project} is not a git repository with commits")
    if is_dirty(project):
        return {"status": "dirty", "sha": head, "reason": "uncommitted changes: the map would not match the commit"}
    names = tracked_sources(project, sources)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{head}.md").write_text(body + "\n", encoding="utf-8")
    meta = {"sha": head, "format": format_version(), "sources": names,
            "savedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (folder / f"{head}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return {"status": "saved", "sha": head, "path": str(folder / f"{head}.md")}


def read_meta(path: Path) -> dict | None:
    """A saved map's metadata when it is whole and of this core version."""
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("format") != format_version():
        return None
    sha, sources = meta.get("sha"), meta.get("sources")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha) or not isinstance(sources, list):
        return None
    return meta if (path.parent / f"{sha}.md").is_file() else None


def find(project: Path) -> dict:
    folder = project_folder(project)
    if folder is None or not folder.is_dir():
        return {"status": "none"}
    best: tuple[int, dict] | None = None
    for meta in filter(None, map(read_meta, sorted(folder.glob("*.json")))):
        if git(project, "merge-base", "--is-ancestor", meta["sha"], "HEAD")[0] != 0:
            continue
        code, count = git(project, "rev-list", "--count", f"{meta['sha']}..HEAD")
        if code == 0 and count.isdigit() and (best is None or int(count) < best[0]):
            best = (int(count), meta)
    if best is None:
        return {"status": "none"}
    meta = best[1]
    changed = changed_since(project, meta["sha"], meta["sources"])
    return {"status": "stale" if changed else "fresh", "sha": meta["sha"], "path": str(folder / f"{meta['sha']}.md"),
            "sources": meta["sources"], "changed": changed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("save", help="save the repo-map span of a context pack under HEAD")
    s.add_argument("--pack", required=True)
    s.add_argument("--sources", nargs="+", required=True, help="tracked files the span was built from, relative to the repository root")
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
