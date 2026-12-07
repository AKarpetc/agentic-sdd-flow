#!/usr/bin/env python3
"""Validate and export portable Agent Skills listed in distribution.json."""

import argparse
import importlib.util
import json
import os
import re
import sys
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_ROOT = os.path.join(REPO_ROOT, "plugins", "agentic-sdd-flow")
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
FORBIDDEN_PATTERNS = [
    ("CLAUDE_PLUGIN_ROOT", re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}")),
    ("agentic-sdd-flow:", re.compile(r"\bagentic-sdd-flow:")),
    ("asf-*:", re.compile(r"\basf-[a-z0-9-]+:")),
    ("mcp__", re.compile(r"\bmcp__")),
    ("Workflow call", re.compile(r"\bWorkflow\s+(?:agentic-sdd-flow|asf-)")),
]


def _load_private_terms_module():
    path = os.path.join(REPO_ROOT, "scripts", "check-private-terms.py")
    spec = importlib.util.spec_from_file_location("check_private_terms", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_frontmatter(text):
    """Parse minimal YAML frontmatter (top-level scalars + nested metadata.*)."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end == -1:
        return None
    block = text[4:end]
    fields = {}
    nested_key = None
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if line.startswith((" ", "\t")) and nested_key:
            stripped = line.strip()
            if ":" in stripped:
                k, v = stripped.split(":", 1)
                fields.setdefault(nested_key, {})[k.strip()] = v.strip().strip('"').strip("'")
            i += 1
            continue
        nested_key = None
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip()
            if val in (">", ">-", "|", "|-"):
                buf = []
                i += 1
                while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                    buf.append(lines[i].strip())
                    i += 1
                fields[key] = " ".join(part for part in buf if part)
                continue
            if val == "":
                nested_key = key
                fields[key] = {}
            else:
                fields[key] = val.strip('"').strip("'")
        i += 1
    return fields


def load_third_party_skills(notices_path):
    """Return skill names referenced as `skills/<name>` in THIRD_PARTY_NOTICES.md."""
    if not os.path.isfile(notices_path):
        return set()
    with open(notices_path, encoding="utf-8") as handle:
        text = handle.read()
    return set(re.findall(r"skills/([A-Za-z0-9_-]+)", text))


def collect_skill_files(skill_dir):
    files = []
    for root, dirs, filenames in os.walk(skill_dir):
        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", "node_modules", ".cache", ".superpowers"))
        for fname in sorted(filenames):
            if fname.endswith(".pyc") or fname == ".DS_Store":
                continue
            files.append(os.path.join(root, fname))
    return files


def validate_skill(root, entry, third_party, denylist_patterns, cpt_mod):
    errors = []
    name = entry.get("name", "")
    skill_dir = os.path.join(root, "skills", name)
    skill_md = os.path.join(skill_dir, "SKILL.md")

    if not os.path.isfile(skill_md):
        return [f"{name}: missing skills/{name}/SKILL.md"]

    if name in third_party:
        errors.append(f"{name}: listed as third-party in THIRD_PARTY_NOTICES.md; own skills only.")

    with open(skill_md, encoding="utf-8") as handle:
        text = handle.read()

    fm = parse_frontmatter(text)
    if not fm:
        errors.append(f"{name}: missing YAML frontmatter in SKILL.md.")
    else:
        fm_name = fm.get("name", "")
        if not isinstance(fm_name, str) or not NAME_RE.match(fm_name) or fm_name != name:
            errors.append(f"{name}: invalid frontmatter 'name' ({fm_name!r}); must match folder and ^[a-z0-9-]{{1,64}}$.")
        desc = fm.get("description", "")
        if not isinstance(desc, str) or not desc.strip() or len(desc) > 1024:
            errors.append(f"{name}: frontmatter 'description' must be non-empty and <= 1024 chars.")
        if not fm.get("license"):
            errors.append(f"{name}: missing frontmatter 'license'.")
        meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
        if not meta.get("version"):
            errors.append(f"{name}: missing frontmatter 'metadata.version'.")

    files = collect_skill_files(skill_dir)
    for fpath in files:
        if cpt_mod.is_binary(fpath):
            continue
        with open(fpath, encoding="utf-8", errors="replace") as handle:
            content = handle.read()
        rel = os.path.relpath(fpath, root)
        for label, pattern in FORBIDDEN_PATTERNS:
            if pattern.search(content):
                errors.append(f"{name}: forbidden plugin coupling ({label}) in {rel}.")

    if denylist_patterns:
        for rel, line_no, label in cpt_mod.scan_files(files, denylist_patterns, root=root):
            errors.append(f"{name}: private term matched ({label}) at {rel}:{line_no}.")

    return errors


def build_zip(skill_dir, name, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, f"{name}.zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fpath in collect_skill_files(skill_dir):
            arcname = os.path.join(name, os.path.relpath(fpath, skill_dir))
            zf.write(fpath, arcname)
    return archive


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate and export portable Agent Skills.")
    parser.add_argument("--root", default=CORE_ROOT, help="Plugin root containing skills/ and distribution.json")
    parser.add_argument("--distribution", default=None, help="Path to distribution.json")
    parser.add_argument("--out-dir", default=None, help="Output directory for .zip bundles")
    parser.add_argument("--check", action="store_true", help="Validate only; do not write .zip files")
    parser.add_argument("--denylist", default=None, help="Path to private-terms denylist")
    parser.add_argument("--allow-missing-denylist", action="store_true", help="Skip denylist if file is absent")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.root)
    dist_path = args.distribution or os.path.join(root, "distribution.json")
    out_dir = args.out_dir or os.path.join(root, "dist", "skills")

    if not os.path.isfile(dist_path):
        print(f"ERROR: distribution file not found at {dist_path}", file=sys.stderr)
        return 2

    with open(dist_path, encoding="utf-8") as handle:
        dist = json.load(handle)

    cpt_mod = _load_private_terms_module()
    denylist = args.denylist or os.environ.get("ASF_DENYLIST") or cpt_mod.DEFAULT_DENYLIST
    denylist_patterns = []
    if os.path.isfile(denylist):
        denylist_patterns = cpt_mod.load_patterns(denylist)
    elif not args.allow_missing_denylist:
        print(f"ERROR: denylist not found at {denylist}; pass --allow-missing-denylist or --denylist", file=sys.stderr)
        return 2

    notices = os.path.join(root, "THIRD_PARTY_NOTICES.md")
    if not os.path.isfile(notices):
        notices = os.path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md")
    third_party = load_third_party_skills(notices)
    all_errors = []
    entries = dist.get("skills") or []
    for entry in entries:
        all_errors.extend(validate_skill(root, entry, third_party, denylist_patterns, cpt_mod))

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if not args.check:
        for entry in entries:
            name = entry["name"]
            archive = build_zip(os.path.join(root, "skills", name), name, out_dir)
            print(f"Exported {archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
