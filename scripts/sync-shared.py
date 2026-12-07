#!/usr/bin/env python3
"""Sync shared helpers from shared/ into the scripts/ directory of every plugin under plugins/."""

import argparse
import json
import os
import re
import shutil
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SHARED_DIR = os.path.join(REPO_ROOT, "shared")
DEFAULT_PACKS_DIR = os.path.join(REPO_ROOT, "plugins")
DEFAULT_CORE_DIR = os.path.join(DEFAULT_PACKS_DIR, "agentic-sdd-flow")
ROLES_BLOCK = re.compile(r"// <pack-roles>\n.*?// </pack-roles>", re.DOTALL)
META_NAME = re.compile(r"^(export const meta = \{\n  name: )'[^']*',", re.MULTILINE)


def _list_shared_files(shared_dir):
    if not os.path.isdir(shared_dir):
        return []
    return sorted(
        name for name in os.listdir(shared_dir)
        if name.endswith(".py") and os.path.isfile(os.path.join(shared_dir, name))
    )


def _list_pack_dirs(packs_dir):
    if not os.path.isdir(packs_dir):
        return []
    result = []
    for entry in sorted(os.listdir(packs_dir)):
        pack_dir = os.path.join(packs_dir, entry)
        if os.path.isfile(os.path.join(pack_dir, "pack.json")) or os.path.isfile(
                os.path.join(pack_dir, ".claude-plugin", "plugin.json")):
            result.append(pack_dir)
    return result


def sync_all(shared_dir, packs_dir, check=False):
    """Copy or verify shared/*.py into <pack>/scripts/. Return list of drifted/missing paths."""
    shared_files = _list_shared_files(shared_dir)
    pack_dirs = _list_pack_dirs(packs_dir)
    drifts = []
    for pack_dir in pack_dirs:
        dest_dir = os.path.join(pack_dir, "scripts")
        for filename in shared_files:
            src = os.path.join(shared_dir, filename)
            dst = os.path.join(dest_dir, filename)
            with open(src, "rb") as handle:
                src_bytes = handle.read()
            dst_bytes = None
            if os.path.isfile(dst):
                with open(dst, "rb") as handle:
                    dst_bytes = handle.read()
            if src_bytes != dst_bytes:
                if check:
                    drifts.append(dst)
                else:
                    os.makedirs(dest_dir, exist_ok=True)
                    shutil.copy2(src, dst)
    return drifts


def render_alias(core_text, alias_name, roles, text=None):
    """The core workflow renamed to the alias, with the pack's roles and workflow text in the pack-roles block."""
    block = ("// <pack-roles>\n// Generated from the core workflow by scripts/sync-shared.py; edit the core file.\n"
             "const PACK_ROLES = %s\nconst PACK_TEXT = %s\n// </pack-roles>"
             % (json.dumps(roles, indent=2), json.dumps(text or {}, indent=2, ensure_ascii=False)))
    text = META_NAME.sub(lambda m: "%s'%s'," % (m.group(1), alias_name), core_text, count=1)
    return ROLES_BLOCK.sub(lambda _: block, text, count=1)


def sync_aliases(packs_dir, core_dir, check=False):
    """Write or verify each pack's alias of the core workflow. Return list of drifted/missing paths."""
    drifts = []
    for pack_dir in _list_pack_dirs(packs_dir):
        manifest = os.path.join(pack_dir, "pack.json")
        if not os.path.isfile(manifest):
            continue
        with open(manifest, encoding="utf-8") as handle:
            pack = json.load(handle)
        alias = pack.get("workflow", "")
        if ":" not in alias:
            continue
        alias_name = alias.split(":", 1)[1]
        source = os.path.join(core_dir, "workflows", pack.get("workflowFrom", "sdd") + ".js")
        with open(source, encoding="utf-8") as handle:
            wanted = render_alias(handle.read(), alias_name, pack.get("roles") or {}, pack.get("workflowText"))
        dst = os.path.join(pack_dir, "workflows", alias_name + ".js")
        current = None
        if os.path.isfile(dst):
            with open(dst, encoding="utf-8") as handle:
                current = handle.read()
        if current != wanted:
            if check:
                drifts.append(dst)
            else:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "w", encoding="utf-8") as handle:
                    handle.write(wanted)
    return drifts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sync shared helpers into every plugin.")
    parser.add_argument("--shared-dir", default=DEFAULT_SHARED_DIR)
    parser.add_argument("--packs-dir", default=DEFAULT_PACKS_DIR)
    parser.add_argument("--core-dir", default=DEFAULT_CORE_DIR)
    parser.add_argument("--check", action="store_true", help="Exit 1 if any pack copy is missing or drifted")
    args = parser.parse_args(argv)

    drifts = sync_all(args.shared_dir, args.packs_dir, check=args.check)
    drifts += sync_aliases(args.packs_dir, args.core_dir, check=args.check)
    if drifts:
        for path in drifts:
            print(f"DRIFT: {path} differs from {args.shared_dir}; run scripts/sync-shared.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
