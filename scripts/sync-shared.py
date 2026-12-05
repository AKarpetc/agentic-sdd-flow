#!/usr/bin/env python3
"""Sync shared helpers from shared/ into each language pack's scripts/ directory."""

import argparse
import os
import shutil
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SHARED_DIR = os.path.join(REPO_ROOT, "shared")
DEFAULT_PACKS_DIR = os.path.join(REPO_ROOT, "plugins")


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
        if os.path.isfile(os.path.join(pack_dir, "pack.json")):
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sync shared helpers into language packs.")
    parser.add_argument("--shared-dir", default=DEFAULT_SHARED_DIR)
    parser.add_argument("--packs-dir", default=DEFAULT_PACKS_DIR)
    parser.add_argument("--check", action="store_true", help="Exit 1 if any pack copy is missing or drifted")
    args = parser.parse_args(argv)

    drifts = sync_all(args.shared_dir, args.packs_dir, check=args.check)
    if drifts:
        for path in drifts:
            print(f"DRIFT: {path} differs from {args.shared_dir}; run scripts/sync-shared.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
