#!/usr/bin/env python3
"""Size a change from counted signals and pick its route: quick, mix, standard or deep.

Signals come from the plan's Files blocks; without a plan, from repository paths named in the brief;
without those, from the pack's brief keywords (then the result is ambiguous below `deep`). Prints one JSON object.
"""

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys

LADDER = ("quick", "light", "mix", "standard", "deep")
AUTO_ROUTES = ("quick", "mix", "standard", "deep")
RISK_CLASSES = ("contract", "migration", "store", "publicEntry", "internalEntry", "infra")
RISK_TIER = {"contract": "deep", "migration": "deep", "infra": "deep", "store": "standard",
             "publicEntry": "mix", "internalEntry": "mix"}
ENTRY_CLASSES = ("publicEntry", "internalEntry")
QUICK_MAX_FILES = 2
MIX_MAX_FILES = 5

FILES_MARKER = re.compile(r"^\s*(?:#+\s*)?\**Files\**\s*:?\s*\**\s*$", re.IGNORECASE)
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\**(?P<label>[A-Za-z ]+?)\**\s*:\s*)?(?P<rest>.+)$")
BACKTICKED = re.compile(r"`([^`]+)`")
BRIEF_PATH = re.compile(r"[\w.@-]*(?:/[\w.@{}-]+)+|[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{1,6}\b")
LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
CHECKBOX = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+\[[ xX]\]")
EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def tier_index(route):
    return LADDER.index(route)


def next_auto(route):
    position = AUTO_ROUTES.index(route)
    return AUTO_ROUTES[min(position + 1, len(AUTO_ROUTES) - 1)]


def higher(a, b):
    return a if tier_index(a) >= tier_index(b) else b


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


def matches_any(path, regexes):
    return any(regex.match(path) for regex in regexes)


def normalise(path):
    path = LINE_SUFFIX.sub("", path.strip().strip("`").replace("\\", "/"))
    while path.startswith("./"):
        path = path[2:]
    return path


def path_like(path, label):
    """A file path: one word with a directory or an extension, or a bare name under a Files label (Dockerfile)."""
    return bool(path) and not re.search(r"\s", path) and ("/" in path or bool(EXTENSION.search(path)) or bool(label))


def plan_files(text):
    """(path, label) pairs from every Files block, in plan order, first label per path.

    A block ends at the first blank line after an item, at a checkbox step, or at any line that is not a list item.
    """
    found, in_block, items = {}, False, 0
    for line in text.splitlines():
        if FILES_MARKER.match(line):
            in_block, items = True, 0
            continue
        if not in_block:
            continue
        if not line.strip():
            in_block = items == 0
            continue
        item = LIST_ITEM.match(line)
        if not item or CHECKBOX.match(line):
            in_block = False
            continue
        items += 1
        label = (item.group("label") or "").strip().lower()
        ticked = BACKTICKED.findall(item.group("rest"))
        candidates = ticked or [item.group("rest").split()[0]]
        for raw in candidates:
            path = normalise(raw)
            if path_like(path, label) and path not in found:
                found[path] = label
    return list(found.items())


def brief_paths(brief, project_dir):
    """Paths named in the brief that exist in the repository."""
    found = []
    for token in BRIEF_PATH.findall(brief):
        path = normalise(token.rstrip(".,;:)"))
        if path and path not in found and os.path.isfile(os.path.join(project_dir, path)):
            found.append(path)
    return [(path, "") for path in found]


def keyword_hits(brief, keywords):
    hits = {}
    lowered = brief.lower()
    for risk in RISK_CLASSES:
        for word in keywords.get(risk, []):
            if re.search(r"\b" + re.escape(word.lower()) + r"(?:s|es)?\b", lowered):
                hits.setdefault(risk, []).append(word)
    return hits


class ProjectIndex:
    """Maps a file to the nearest directory holding a project marker; the repository root otherwise."""

    def __init__(self, root, markers):
        self.root = root
        self.markers = [glob_regex(m) for m in markers]
        self.cache = {}

    def has_marker(self, rel_dir):
        if rel_dir not in self.cache:
            full = os.path.join(self.root, rel_dir) if rel_dir else self.root
            names = sorted(os.listdir(full)) if os.path.isdir(full) else []
            self.cache[rel_dir] = any(matches_any(name, self.markers) for name in names
                                      if os.path.isfile(os.path.join(full, name)))
        return self.cache[rel_dir]

    def project_of(self, path):
        parts = path.split("/")[:-1]
        while parts:
            rel_dir = "/".join(parts)
            if self.has_marker(rel_dir):
                return rel_dir
            parts.pop()
        return "."


def is_new(path, label, project_dir):
    if label in ("create", "new", "add"):
        return True
    if label:
        return False
    return not os.path.exists(os.path.join(project_dir, path))


def route_for(files, projects, risk_tiers):
    route = "quick"
    for tier in risk_tiers:
        route = higher(route, tier)
    if files is not None:
        if files > MIX_MAX_FILES:
            route = higher(route, "standard")
        elif files > QUICK_MAX_FILES:
            route = higher(route, "mix")
    if projects is not None and projects >= 2:
        route = higher(route, "deep")
    return route


def clamp(route, cap):
    """The route, or the highest automatic route at or below the cap; `light` is never returned."""
    if cap is None or tier_index(route) <= tier_index(cap):
        return route
    return [r for r in AUTO_ROUTES if tier_index(r) <= tier_index(cap)][-1]


def size(project_dir, pack, plan_text=None, brief=None, cap=None):
    risk_globs = {risk: [glob_regex(g) for g in (pack.get("risk") or {}).get(risk, [])] for risk in RISK_CLASSES}
    test_globs = [glob_regex(g) for g in pack.get("testGlobs") or []]
    reasons = []

    entries = plan_files(plan_text) if plan_text else []
    source = "plan" if entries else None
    if not entries and brief:
        entries = brief_paths(brief, project_dir)
        source = "brief-paths" if entries else "brief-keywords"
    if source is None:
        raise ValueError("no Files blocks in the plan and no brief to size from")

    risk = {name: False for name in RISK_CLASSES}
    risk_tiers, keyword_tiers = [], []
    if source != "plan" and brief:
        for name, words in keyword_hits(brief, pack.get("riskKeywords") or {}).items():
            risk[name] = True
            keyword_tiers.append(RISK_TIER[name])
            reasons.append("%s keyword: %s -> %s" % (name, ", ".join(words), RISK_TIER[name]))
    if source == "brief-keywords":
        files = projects = None
        risk_tiers = keyword_tiers
        reasons.append("no repository path in the brief: signals from keywords only")
    else:
        production = [(p, label) for p, label in entries if label != "test" and not matches_any(p, test_globs)]
        index = ProjectIndex(project_dir, pack.get("projectMarkers") or pack.get("detect") or [])
        files = len(production)
        project_set = sorted({index.project_of(p) for p, _ in production})
        projects = len(project_set)
        for path, label in production:
            for name in RISK_CLASSES:
                if not matches_any(path, risk_globs[name]):
                    continue
                risk[name] = True
                if name in ENTRY_CLASSES and not is_new(path, label, project_dir):
                    reasons.append("%s: %s (existing entry point, not raised)" % (name, path))
                    continue
                risk_tiers.append(RISK_TIER[name])
                reasons.append("%s: %s -> %s" % (name, path, RISK_TIER[name]))
        reasons.insert(0, "files: %d production file(s) from %s" % (files, source))
        reasons.insert(1, "projects: %d (%s)" % (projects, ", ".join(project_set) or "none"))

    route = route_for(files, projects, risk_tiers)
    if source == "brief-keywords":
        candidates = {route, next_auto(route)}
    else:
        candidates = {route} | {route_for(n, projects, risk_tiers) for n in (files - 1, files + 1) if n >= 0}
        # A risk the brief's words name but its paths do not show is a second opinion, not a decision.
        if keyword_tiers:
            candidates.add(route_for(files, projects, risk_tiers + keyword_tiers))
    capped = clamp(route, cap)
    candidates = sorted({clamp(c, cap) for c in candidates}, key=tier_index)

    result = {"signals": {"source": source, "files": files, "projects": projects, "risk": risk}, "route": capped}
    if capped != route:
        result["capped_from"] = route
        reasons.append("capped: %s -> %s" % (route, capped))
    result["ambiguous"] = len(candidates) > 1
    if len(candidates) > 1:
        result["candidates"] = candidates
    result["reasons"] = reasons
    return result


# Written by hand for people or by a tool: neither makes the code of a change larger.
NOT_CODE = [glob_regex(g) for g in ("**/*.md", "**/*.lock", "**/package-lock.json", "**/pnpm-lock.yaml", "**/packages.lock.json")]


def measure(project_dir, pack=None, plan_text=None, base=None, head="HEAD"):
    """What a finished change (`base`...`head`, the whole repository) or a plan amounts to: production files, their changed
    lines, projects and risk classes. None is what cannot be told: projects and risks without a pack, the lines of a plan, of a
    binary file or of a submodule."""
    known = pack or {}
    markers = known.get("projectMarkers") or known.get("detect") or []
    if plan_text is not None:
        entries = [(path, label, None, is_new(path, label, project_dir)) for path, label in plan_files(plan_text)]
        if not entries:
            raise ValueError("no Files blocks in the plan")
        project_of = ProjectIndex(project_dir, markers).project_of
    else:
        entries, tracked = diff_files(project_dir, base, head)
        folders = {os.path.dirname(path) for path in tracked if any(fnmatch.fnmatch(os.path.basename(path), m) for m in markers)}
        project_of = lambda path: next((d for d in parents(path) if d in folders), "")  # noqa: E731
    tests = [glob_regex(g) for g in known.get("testGlobs") or []]
    production = [e for e in entries if e[1] != "test" and not matches_any(e[0], tests) and not matches_any(e[0], NOT_CODE)]
    risk = []
    for name in RISK_CLASSES:
        globs = [glob_regex(g) for g in (known.get("risk") or {}).get(name, [])]
        if any(matches_tail(path, globs) and (new or name not in ENTRY_CLASSES) for path, _, _, new in production):
            risk.append(name)
    lines = [e[2] for e in production]
    return {"files": len(production), "lines": None if None in lines or plan_text is not None else sum(lines),
            "projects": len({project_of(e[0]) for e in production}) if pack else None, "risk": risk if pack else None}


def parents(path):
    """The folders a path lies in, the nearest first, the root as an empty name."""
    out = []
    while path:
        path = os.path.dirname(path)
        out.append(path)
    return out


def matches_tail(path, regexes):
    """A glob fits the path or any tail of it: a pack's globs start at the project, a path at the repository."""
    parts = path.split("/")
    return any(matches_any("/".join(parts[i:]), regexes) for i in range(len(parts)))


def diff_files(project_dir, base, head):
    """(path, "", changed lines, whether it is new) of every file the branch changed since it left `base`, and all files
    of both ends."""
    def git(*argv):
        out = subprocess.run(["git", "-C", project_dir, *argv], capture_output=True, text=True, errors="replace", timeout=60)
        if out.returncode != 0:
            raise ValueError("git %s %s..%s: %s" % (argv[0], base, head, (out.stderr.strip().splitlines() or ["failed"])[0]))
        return [row for row in out.stdout.split("\0") if row]

    span = "%s...%s" % (base, head)
    shape = ("diff", "--no-renames", "--no-relative", "--ignore-submodules=none", "-z")
    raw = git(*shape, "--raw", span, "--")
    if not raw:
        raise ValueError("nothing differs in %s: commit the work first" % span)
    status = {path: meta.split() for meta, path in zip(raw[::2], raw[1::2])}
    entries = []
    for row in git(*shape, "--numstat", span, "--"):
        plus, minus, path = row.split("\t", 2)
        old_mode, new_mode, _, _, letter = status[path]
        counted = plus.isdigit() and minus.isdigit() and "160000" not in (old_mode.lstrip(":"), new_mode)
        entries.append((path, "", int(plus) + int(minus) if counted else None, letter == "A"))
    tracked = {path for end in (base, head) for path in git("ls-tree", "-r", "--full-tree", "--name-only", "-z", end)}
    return entries, tracked


def read_arg_text(value):
    if value and value.startswith("@"):
        with open(value[1:], encoding="utf-8") as handle:
            return handle.read()
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-dir", default=".", help="repository root the plan's paths are relative to")
    parser.add_argument("--pack-manifest", required=True, help="the language pack's pack.json")
    parser.add_argument("--plan", help="plan markdown with Files blocks")
    parser.add_argument("--brief", help="brief text, or @file")
    parser.add_argument("--cap", choices=LADDER, help="highest route to return")
    args = parser.parse_args(argv)

    try:
        with open(args.pack_manifest, encoding="utf-8") as handle:
            pack = json.load(handle)
        plan_text = None
        if args.plan:
            with open(args.plan, encoding="utf-8") as handle:
                plan_text = handle.read()
        brief = read_arg_text(args.brief)
        result = size(os.path.abspath(args.project_dir), pack, plan_text, brief, args.cap)
    except (OSError, ValueError) as error:
        print("size.py: %s" % error, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
