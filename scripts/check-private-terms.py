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


ZERO = "0" * 40


def scan_text(lines, patterns):
    """Labels of the denylist entries that match any of `lines`."""
    return [label for line in lines for label, regex in patterns if regex.search(line)]


def scan_history(rev_args, patterns):
    """Return `<sha> <where>: matched <label>` lines for every added line, message and author in the commits."""
    hits = []
    shas = subprocess.check_output(["git", "rev-list", *rev_args], text=True).split()
    for sha in shas:
        short = sha[:7]
        meta = subprocess.check_output(["git", "show", "-s", "--format=%an <%ae>%n%cn <%ce>", sha], text=True)
        for label in scan_text(meta.splitlines(), patterns):
            hits.append(f"{short} author: matched {label}")
        message = subprocess.check_output(["git", "show", "-s", "--format=%B", sha], text=True)
        for label in scan_text(message.splitlines(), patterns):
            hits.append(f"{short} message: matched {label}")
        patch = subprocess.check_output(["git", "show", "--format=", "--no-color", "--unified=0", sha],
                                        text=True, errors="replace")
        path = "?"
        for line in patch.splitlines():
            if line.startswith("+++ "):
                path = line[6:] if line.startswith("+++ b/") else line[4:]
            elif line.startswith("+"):
                for label in scan_text([line[1:]], patterns):
                    hits.append(f"{short} {path}: matched {label}")
    return hits


def pushed_revisions(stdin_text):
    """rev-list arguments for the commits a pre-push hook is about to send (git passes the refs on stdin)."""
    args = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:
            continue
        local_sha, remote_sha = parts[1], parts[3]
        known = subprocess.run(["git", "cat-file", "-e", remote_sha + "^{commit}"], capture_output=True).returncode == 0
        if remote_sha == ZERO or not known:
            # A new ref, or a force push over a tip this clone never had: scan what no remote ref already holds.
            args += [local_sha, "--not", "--remotes"]
        else:
            args += [f"{remote_sha}..{local_sha}"]
    return args


def git_files(rev_range=None):
    """List tracked files or files changed in rev_range."""
    cmd = ["git", "diff", "--name-only", "--diff-filter=ACMRTUXB", rev_range] if rev_range else ["git", "ls-files"]
    out = subprocess.check_output(cmd, text=True)
    return [line for line in out.splitlines() if line]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check files against an external private-terms denylist.")
    parser.add_argument("--denylist", help="Path to denylist file (default: $ASF_DENYLIST or ~/.config/agentic-sdd-flow/denylist.txt)")
    parser.add_argument("--range", dest="rev_range", help="Git revision range to scan (e.g. origin/main..HEAD)")
    parser.add_argument("--pre-push", action="store_true",
                        help="Scan the commits being pushed, read from stdin as git passes them to a pre-push hook")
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
    if args.rev_range or args.pre_push:
        rev_args = [args.rev_range] if args.rev_range else pushed_revisions(sys.stdin.read())
        history = []
        # One rev-list per pushed ref: a new branch's "--not --remotes" must not swallow another ref's range.
        while rev_args:
            if len(rev_args) >= 3 and rev_args[1] == "--not":
                chunk, rev_args = rev_args[:3], rev_args[3:]
            else:
                chunk, rev_args = rev_args[:1], rev_args[1:]
            history += scan_history(chunk, patterns)
        for hit in history:
            print(hit)
        tree_hits = scan_files(git_files(), patterns, root=os.getcwd()) if args.pre_push else []
        for rel, line_no, label in tree_hits:
            print(f"{rel}:{line_no}: matched {label}")
        return 1 if history or tree_hits else 0
    targets = args.files if args.files else git_files()
    hits = scan_files(targets, patterns, root=os.getcwd())
    for rel, line_no, label in hits:
        print(f"{rel}:{line_no}: matched {label}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
