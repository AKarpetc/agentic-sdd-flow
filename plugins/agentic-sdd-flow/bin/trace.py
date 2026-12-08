#!/usr/bin/env python3
"""List acceptance criteria (AC-n) of a spec that no test in a branch diff, or no plan task, carries.

Diff mode prints `AC-3 has no test` per uncovered id; plan mode prints `AC-3 is not referenced by any task`.
A criterion marked `(process)` (`- AC-9 (process): the whole suite passes`) is a rule of the run that no test
or task carries: both modes skip it and list it on stderr.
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
PROCESS_ID = re.compile(r"\b(AC-\d+)\b[*_`\]]*\s*\(process\)", re.IGNORECASE)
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
    return spec_criteria(text)[0]


def spec_criteria(text):
    """(every criterion id, the ids marked `(process)`), read from the same lines."""
    lines = list(prose_lines(text))
    found, process, level = set(), set(), None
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
                process.update(m for m in PROCESS_ID.findall(line) if m == leading.group(1))
    if not found:
        found = {m for line in lines for m in AC_ID.findall(line)}
        process = {m for line in lines for m in PROCESS_ID.findall(line)}
    return found, process


def plan_ids(text):
    return {m for line in prose_lines(text) if PLAN_AC_LINE.match(line) for m in AC_ID.findall(line)}


C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def diff_path(target):
    """The path of a `+++ ` header: git adds a TAB after a name with a space and C-quotes an unusual one."""
    target = target.rstrip("\t")
    if target.startswith('"') and target.endswith('"') and len(target) > 1:
        raw, body, i = bytearray(), target[1:-1], 0
        while i < len(body):
            if body[i] == "\\" and i + 1 < len(body):
                if body[i + 1:i + 4].isdigit() and len(body[i + 1:i + 4]) == 3:
                    raw.append(int(body[i + 1:i + 4], 8))
                    i += 4
                    continue
                raw.append(C_ESCAPES.get(body[i + 1], ord(body[i + 1])))
                i += 2
                continue
            raw.extend(body[i].encode("utf-8"))
            i += 1
        target = raw.decode("utf-8", errors="replace")
    if target == "/dev/null":
        return None
    return target[2:] if target.startswith("b/") else target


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
            path = diff_path(line[4:])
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
            found.add(normalise_id(match.group(1) if regex.groups else match.group(0)))
    return found


def normalise_id(tag):
    """`ac3` or `AC3` from a test name reads as the spec's `AC-3`."""
    bare = re.fullmatch(r"(?i)ac[-_]?(\d+)", tag or "")
    return "AC-%s" % bare.group(1) if bare else tag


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
        wanted, process = spec_criteria(read(args.spec))
        if not wanted:
            raise ValueError("%s has no AC- ids: number the acceptance criteria AC-1, AC-2, ..." % args.spec)
        wanted -= process
        if args.plan:
            missing = wanted - plan_ids(read(args.plan))
            message = "%s is not referenced by any task"
        else:
            missing = wanted - tagged_ids(args.project_dir, args.diff, args.pattern, args.tests)
            message = "%s has no test"
    except (OSError, ValueError, re.error) as error:
        print("trace.py: %s" % error, file=sys.stderr)
        return 2
    for ac_id in sorted(process, key=ac_key):
        print("%s is a process criterion: not traced" % ac_id, file=sys.stderr)
    for ac_id in sorted(missing, key=ac_key):
        print(message % ac_id)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
