#!/usr/bin/env python3
"""Coverage of the Swift lines a branch changed, from an Xcode result bundle (xccov) or an lcov file.

Usage:
  coverage_diff.py --repo <dir> --base <rev> --xcresult <bundle.xcresult>
  coverage_diff.py --repo <dir> --base <rev> --lcov <coverage.lcov>

Changed lines are the added lines of `git diff <base>` (committed and uncommitted) in production `.swift` files;
test files and build output are left out. Prints the quality-gate JSON
`{coverage: pass|fail|not run, reason, uncovered: [{file, line}], files: [...]}`: `fail` when a changed executable
line ran zero times, `not run` when the coverage data has none of the changed files.
"""

import argparse
import json
import os
import re
import subprocess
import sys

TEST_PATH = re.compile(r"(?:^|/)[^/]*Tests/|Tests\.swift$")
EXCLUDED = re.compile(r"(?:^|/)(?:build|\.build|DerivedData|Pods|Carthage|\.swiftpm)/")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def changed_lines(repo, base):
    """{repo-relative path: sorted added line numbers} for production Swift files."""
    top = git(repo, "rev-parse", "--show-toplevel").strip()
    prefix = os.path.relpath(os.path.realpath(repo), os.path.realpath(top))
    diff = git(repo, "diff", "-U0", "--no-color", "--diff-filter=AM", base, "--", ".")
    result, path = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[4:]
            path = name[2:] if name.startswith("b/") else None
            if path and prefix != ".":
                path = os.path.relpath(path, prefix)
            if path and (not path.endswith(".swift") or TEST_PATH.search(path) or EXCLUDED.search(path)):
                path = None
            continue
        match = HUNK.match(line)
        if match and path:
            start, count = int(match.group(1)), int(match.group(2) or "1")
            result.setdefault(path, set()).update(range(start, start + count))
    return {p: sorted(lines) for p, lines in result.items() if lines}


def lcov_hits(path):
    """{absolute or relative source path: {line: hits}} from an lcov tracefile."""
    hits, current = {}, None
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line.startswith("SF:"):
                current = hits.setdefault(line[3:], {})
            elif line.startswith("DA:") and current is not None:
                number, count = line[3:].split(",")[:2]
                current[int(number)] = current.get(int(number), 0) + int(float(count))
    return hits


def xccov(*args):
    proc = subprocess.run(["xcrun", "xccov", "view", *args], capture_output=True, text=True, timeout=300)
    return proc.stdout if proc.returncode == 0 else ""


def xcresult_hits(bundle, wanted):
    """{source path: {line: hits}} for the files of `wanted` (repo-relative) that the bundle covers."""
    listed = [line.strip() for line in xccov("--archive", "--file-list", bundle).splitlines() if line.strip()]
    hits = {}
    for rel in wanted:
        source = next((p for p in listed if p.endswith("/" + rel) or p == rel), None)
        if source is None:
            continue
        try:
            data = json.loads(xccov("--archive", "--file", source, "--json", bundle) or "{}")
        except ValueError:
            continue
        lines = data.get(source, []) if isinstance(data, dict) else []
        hits[source] = {item["line"]: item.get("executionCount") or 0
                        for item in lines if isinstance(item, dict) and item.get("isExecutable")}
    return hits


def match(rel, hits):
    return next((hits[p] for p in hits if p == rel or p.endswith("/" + rel)), None)


def report(changed, hits):
    files, uncovered = [], []
    for rel, lines in sorted(changed.items()):
        per_line = match(rel, hits)
        if per_line is None:
            files.append({"file": rel, "changed": len(lines), "measured": False})
            continue
        executable = [n for n in lines if n in per_line]
        missed = [n for n in executable if per_line[n] == 0]
        uncovered += [{"file": rel, "line": n} for n in missed]
        files.append({"file": rel, "changed": len(lines), "executable": len(executable),
                      "covered": len(executable) - len(missed), "measured": True})
    if not changed:
        return {"coverage": "pass", "reason": "no changed production Swift lines", "uncovered": [], "files": []}
    if not any(f["measured"] for f in files):
        return {"coverage": "not run", "reason": "the coverage data holds none of the changed files",
                "uncovered": [], "files": files}
    status = "fail" if uncovered else "pass"
    reason = "%d changed executable line(s) never ran" % len(uncovered) if uncovered else "every changed line ran"
    return {"coverage": status, "reason": reason, "uncovered": uncovered, "files": files}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--xcresult")
    source.add_argument("--lcov")
    args = parser.parse_args(argv)
    try:
        changed = changed_lines(args.repo, args.base)
    except subprocess.CalledProcessError as error:
        print(json.dumps({"coverage": "not run", "reason": "git diff failed: %s" % error.stderr.strip()}))
        return 0
    hits = lcov_hits(args.lcov) if args.lcov else xcresult_hits(args.xcresult, changed)
    print(json.dumps(report(changed, hits), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
