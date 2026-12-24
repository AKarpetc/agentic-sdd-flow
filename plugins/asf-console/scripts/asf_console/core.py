"""Finds the agentic-sdd-flow core plugin and puts its modules on the import path."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import ConsoleError

CORE = "agentic-sdd-flow"
REQUIRED = (0, 13, 0)
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)\Z")


def _version(text: str) -> tuple[int, ...]:
    match = VERSION_RE.match(text)
    return tuple(map(int, match.groups())) if match else ()


def _is_core(root: Path) -> bool:
    return (root / "scripts" / "asf_hub").is_dir()


def find(plugin_root: Path) -> Path:
    """The core beside this plugin in a marketplace checkout, else the newest one of the plugin cache, where plugins
    lie as <plugin>/<version>."""
    sibling = plugin_root.parent / CORE
    if _is_core(sibling):
        return sibling
    cache = plugin_root.parent.parent / CORE
    versions = [p for p in cache.glob("*") if _version(p.name) and _is_core(p)]
    if not versions:
        raise ConsoleError(f"the {CORE} plugin is not installed next to {plugin_root}: "
                           f"run claude plugin install {CORE}@{CORE}")
    return max(versions, key=lambda p: _version(p.name))


def load(plugin_root: Path) -> str:
    """Puts the core's scripts first on the import path and returns the core's version; an old core is refused."""
    root = find(plugin_root)
    version = str(json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version"))
    if _version(version) < REQUIRED:
        raise ConsoleError(f"{CORE} {version} is too old: asf-console needs {'.'.join(map(str, REQUIRED))} or newer; "
                           f"run claude plugin update {CORE}@{CORE}")
    scripts = str(root / "scripts")
    if scripts in sys.path:
        sys.path.remove(scripts)
    sys.path.insert(0, scripts)
    return version
