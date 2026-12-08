#!/usr/bin/env python3
"""List acceptance criteria (AC-n) of a spec that no test in a branch diff, or no plan task, carries.

Diff mode prints `AC-3 has no test` per uncovered id; plan mode prints `AC-3 is not referenced by any task`.
Exit 0 when nothing is printed, 1 when something is, 2 on bad input (a spec without AC- ids included).
"""

import argparse
import re
import subprocess
import sys

AC_ID = re.compile(r"\bAC-\d+\b")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
SECTION_TITLE = re.compile(r"acceptance criteria", re.IGNORECASE)
LEADING_ID = re.compile(r"^\s*(?:(?:[-*+]|\d+\.)\s+|\|\s*)[*_`\[]*(AC-\d+)\b")
PLAN_AC_LINE = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*AC[*_]*\s*:", re.IGNORECASE)


def glob_regex(pattern):
    """A path glob where `**` spans directories and `*`/`?` stay inside one segment."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def ac_key(ac_id):
    return int(ac_id.split("-", 1)[1])


def prose_lines(text):
    """Lines outside fenced code blocks."""
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            yield line


def spec_ids(text):
    """Ids leading a list item or table row of an Acceptance criteria section; every id in the spec otherwise."""
    lines = list(prose_lines(text))
    found, level = set(), None
    for line in lines:
        heading = HEADING.match(line)
        if heading:
            depth = len(heading.group(1))
            if SECTION_TITLE.search(heading.group(2)):
                level = depth
                continue
            if level is not None and depth <= level:
                level = None
        if level is not None:
            leading = LEADING_ID.match(line)
            if leading:
                found.add(leading.group(1))
    if not found:
        found = {m for line in lines for m in AC_ID.findall(line)}
    return found


def plan_ids(text):
    return {m for line in prose_lines(text) if PLAN_AC_LINE.match(line) for m in AC_ID.findall(line)}


def added_lines(project_dir, diff_range):
    """(path, text) of every added line in the diff."""
    output = subprocess.run(["git", "-C", project_dir, "diff", "--unified=0", "--no-color", "--no-ext-diff",
                             "--src-prefix=a/", "--dst-prefix=b/", diff_range],
                            capture_output=True, text=True)
    if output.returncode != 0:
        raise ValueError("git diff %s failed: %s" % (diff_range, output.stderr.strip()))
    path = None
    for line in output.stdout.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and path is not None:
            yield path, line[1:]


def tagged_ids(project_dir, diff_range, pattern, test_globs):
    regex = re.compile(pattern)
    globs = [glob_regex(g) for g in test_globs]
    found = set()
    for path, text in added_lines(project_dir, diff_range):
        if globs and not any(g.match(path) for g in globs):
            continue
        for match in regex.finditer(text):
            found.add(normalise(match.group(1) if regex.groups else match.group(0)))
    return found


def normalise(ac_id):
    """`AC3`, `AC_3` and `ac3` (ids inside identifiers) read as `AC-3`."""
    match = re.fullmatch(r"AC[-_]?(\d+)", ac_id or "", re.IGNORECASE)
    return "AC-%s" % match.group(1) if match else ac_id


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True, help="spec markdown holding the AC-n criteria")
    parser.add_argument("--diff", help="git range whose added test lines are scanned, e.g. main..HEAD")
    parser.add_argument("--plan", help="plan markdown; prints ids no task's AC: line references")
    parser.add_argument("--project-dir", default=".", help="git repository the range belongs to")
    parser.add_argument("--pattern", default=r"AC-\d+", help="regex for a test's AC tag; group 1 is the id if present")
    parser.add_argument("--tests", nargs="+", default=[], help="globs of test files; every changed file when omitted")
    args = parser.parse_args(argv)
    if bool(args.diff) == bool(args.plan):
        parser.error("give exactly one of --diff or --plan")

    try:
        wanted = spec_ids(read(args.spec))
        if not wanted:
            raise ValueError("%s has no AC- ids: number the acceptance criteria AC-1, AC-2, ..." % args.spec)
        if args.plan:
            missing = wanted - plan_ids(read(args.plan))
            message = "%s is not referenced by any task"
        else:
            missing = wanted - tagged_ids(args.project_dir, args.diff, args.pattern, args.tests)
            message = "%s has no test"
    except (OSError, ValueError, re.error) as error:
        print("trace.py: %s" % error, file=sys.stderr)
        return 2
    for ac_id in sorted(missing, key=ac_key):
        print(message % ac_id)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
