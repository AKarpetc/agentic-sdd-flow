#!/usr/bin/env python3
"""Scan repository files for private terms using an external denylist."""

import argparse
import os
import re
import subprocess
import sys

DEFAULT_DENYLIST = os.path.expanduser("~/.config/agentic-sdd-flow/denylist.txt")


def load_patterns(path):
    """Load non-empty, non-comment lines as (label, compiled regex) pairs."""
    patterns = []
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("re:"):
                patterns.append((line, re.compile(line[3:], re.IGNORECASE)))
            else:
                patterns.append((line, re.compile(re.escape(line), re.IGNORECASE)))
    return patterns


def is_binary(path):
    """Return True if the file looks binary (contains NUL in its leading chunk)."""
    try:
        with open(path, "rb") as handle:
            return b"\x00" in handle.read(8192)
    except OSError:
        return True


def scan_files(files, patterns, root="."):
    """Return (relpath, line_no, label) tuples for every denylist match."""
    hits = []
    root_abs = os.path.abspath(root)
    for path in files:
        full = path if os.path.isabs(path) else os.path.join(root_abs, path)
        if not os.path.isfile(full) or is_binary(full):
            continue
        rel = os.path.relpath(full, root_abs)
        try:
            with open(full, encoding="utf-8", errors="replace") as handle:
                for line_no, line in enumerate(handle, start=1):
                    for label, regex in patterns:
                        if regex.search(line):
                            hits.append((rel, line_no, label))
        except OSError:
            continue
    return hits


def git_files(rev_range=None):
    """List tracked files or files changed in rev_range."""
    cmd = ["git", "diff", "--name-only", "--diff-filter=ACMRTUXB", rev_range] if rev_range else ["git", "ls-files"]
    out = subprocess.check_output(cmd, text=True)
    return [line for line in out.splitlines() if line]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check files against an external private-terms denylist.")
    parser.add_argument("--denylist", help="Path to denylist file (default: $ASF_DENYLIST or ~/.config/agentic-sdd-flow/denylist.txt)")
    parser.add_argument("--range", dest="rev_range", help="Git revision range to scan (e.g. origin/main..HEAD)")
    parser.add_argument("--allow-missing", action="store_true", help="Exit 0 when the denylist file does not exist")
    parser.add_argument("files", nargs="*", help="Files to scan (defaults to git ls-files)")
    args = parser.parse_args(argv)

    denylist = args.denylist or os.environ.get("ASF_DENYLIST") or DEFAULT_DENYLIST
    if not os.path.isfile(denylist):
        if args.allow_missing:
            print(f"denylist not found at {denylist}; skipping (--allow-missing)", file=sys.stderr)
            return 0
        print(f"denylist not found at {denylist}; set ASF_DENYLIST or pass --denylist", file=sys.stderr)
        return 2

    patterns = load_patterns(denylist)
    targets = args.files if args.files else git_files(args.rev_range)
    hits = scan_files(targets, patterns, root=os.getcwd())
    for rel, line_no, label in hits:
        print(f"{rel}:{line_no}: matched {label}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
