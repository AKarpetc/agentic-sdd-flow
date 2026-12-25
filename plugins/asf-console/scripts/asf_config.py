#!/usr/bin/env python3
"""Shared helpers: locate the consuming project's root and read `.claude/agentic-sdd-flow.json`."""

from __future__ import annotations

import json
import os
import re
import subprocess

CONFIG_REL = os.path.join(".claude", "agentic-sdd-flow.json")
DEFAULT_OVERLAY_REL = os.path.join(".claude", "rules", "OVERLAY-CONTRACT.md")

DEFAULTS = {
    "taskKeyPattern": r"[A-Z][A-Z0-9]+-\d+",
    "plansDir": "temp/plans",
    "adrDir": "docs/architecture/decisions",
    "docsPaths": ["docs", "CLAUDE.md"],
    "projects": {},
    "checks": {},
    "routing": {},  # {"default": quick|mix|light|standard|deep, "maxAutoTier": ...} — see routing_policy()
    "extensions": {},
    "overlayContract": DEFAULT_OVERLAY_REL,
}


def _has_marker(directory):
    return (os.path.isfile(os.path.join(directory, CONFIG_REL))
            or os.path.isfile(os.path.join(directory, DEFAULT_OVERLAY_REL)))


def find_project_root(start=None):
    """CLAUDE_PROJECT_DIR if set; otherwise walk up from `start` to the first directory that
    holds a plugin config or overlay contract; otherwise the git top-level; otherwise `start`."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    return root_above(start or os.getcwd())


def root_above(folder):
    """The project a folder the user named belongs to, whatever project the session runs in."""
    current = os.path.abspath(folder)
    probe = current
    while True:
        if _has_marker(probe):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        top = subprocess.run(["git", "-C", current, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if top.returncode == 0 and top.stdout.strip():
            return top.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return current


TIERS = ["quick", "mix", "light", "standard", "deep"]


def routing_policy(cfg):
    """The repository's routing preference, normalised: {"default": <tier>, "maxAutoTier": <tier>}.

    `default` is the route to take when nothing in the brief demands more; `maxAutoTier` is the highest
    route the sizing gate may pick on its own — above it the user has to say so. Unknown tier names are
    dropped rather than guessed, so a typo turns the policy off instead of silently routing somewhere."""
    if str(os.environ.get("ASF_ROUTING_POLICY", "")).strip().lower() in ("off", "0", "ignore", "none"):
        return {}  # the plugin's own evals measure the sizing gate; a host policy would decide for it
    raw = cfg.get("routing")
    if not isinstance(raw, dict):
        return {}
    policy = {}
    for key in ("default", "maxAutoTier"):
        value = str(raw.get(key, "")).strip().lower()
        if value in TIERS:
            policy[key] = value
    if isinstance(raw.get("note"), str) and raw["note"].strip():
        policy["note"] = raw["note"].strip()
    return policy


def load_config(root):
    """Merged config: DEFAULTS overridden by `.claude/agentic-sdd-flow.json` when present."""
    merged = json.loads(json.dumps(DEFAULTS))
    path = os.path.join(root, CONFIG_REL)
    if not os.path.isfile(path):
        return merged
    try:
        with open(path, encoding="utf-8") as handle:
            user = json.load(handle)
    except (OSError, ValueError):
        return merged
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def overlay_contract_path(root, cfg):
    path = cfg.get("overlayContract") or DEFAULT_OVERLAY_REL
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return path if os.path.isfile(path) else None


EXTENSION_KEYS = ("roles", "extraReviewers", "finalReview", "onDone", "testing", "texts", "contracts", "handoffs")


def _as_str_list(value):
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _as_opt_str(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _str_map(value):
    if not isinstance(value, dict):
        return {}
    return {
        k.strip(): v.strip()
        for k, v in value.items()
        if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
    }


def _contract_entries(value):
    """`extensions.contracts` as `{"path", "paths"}` entries; a plain string is a contract with no globs."""
    items = value if isinstance(value, list) else [value]
    entries = []
    for item in items:
        if isinstance(item, str) and item.strip():
            entries.append({"path": item.strip(), "paths": []})
        elif isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            entries.append({"path": item["path"].strip(), "paths": _as_str_list(item.get("paths"))})
    return entries


def _glob_regex(pattern: str) -> str:
    out = []
    i = 0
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
    return "".join(out)


def path_matches(path: str, pattern: str) -> bool:
    """Glob match on a POSIX relative path: `*` and `?` stay in one segment, `**/` spans zero or more directories."""
    while path.startswith("./"):
        path = path[2:]
    while pattern.startswith("./"):
        pattern = pattern[2:]
    return re.fullmatch(_glob_regex(pattern), path, re.DOTALL) is not None


def legacy_handoffs(cfg):
    """The top-level `handoffs` map of configs written before `extensions.handoffs`."""
    return _str_map(cfg.get("handoffs"))


def extensions_config(cfg):
    """Return (normalized_extensions, warnings) from a loaded config dict.

    A top-level `handoffs` map is still read for one version, merged under `extensions.handoffs`
    (which wins per key), with a deprecation warning.
    """
    raw = cfg.get("extensions") if isinstance(cfg.get("extensions"), dict) else {}
    roles = _str_map(raw.get("roles"))
    normalized = {
        "roles": roles,
        "extraReviewers": _as_str_list(raw.get("extraReviewers")),
        "finalReview": _as_opt_str(raw.get("finalReview")),
        "onDone": _as_str_list(raw.get("onDone")),
        "testing": _as_opt_str(raw.get("testing")),
        "texts": _as_opt_str(raw.get("texts")),
        "contracts": _contract_entries(raw.get("contracts")),
        "handoffs": _str_map(raw.get("handoffs")),
    }
    warnings = []
    legacy = legacy_handoffs(cfg)
    if legacy:
        warnings.append(
            "Config key 'handoffs' is deprecated and will be removed in the next version; move it to 'extensions.handoffs'."
        )
        normalized["handoffs"] = {**legacy, **normalized["handoffs"]}
    return normalized, warnings


ORCHESTRATION_TOOLS = ("claude", "antigravity")

ORCHESTRATION_DEFAULTS = {
    "tools": {
        "claude": {"command": "claude", "model": None},
        "antigravity": {"command": "agy", "model": None},
    },
    "worktreeRoot": None,
    "branchPattern": "feature/{key}",
    "lockKind": "ticket",
    "dir": "temp/plans/orchestrate",
    "trackSessions": False,
    "relay": {"at": 0.7, "max": 5, "handoffTimeout": "10m", "window": {"default": 1000000, "haiku": 200000}},
    "resources": {},
}
RELAY_KEYS = ("at", "max", "handoffTimeout", "window")
RESOURCE_KEYS = ("workerMemoryGB", "workerCpus", "reserveMemory", "reserveCpu", "maxWorkers", "warmup", "pauseBelow",
                 "resumeAbove", "guardInterval", "guardCooldown", "nice")


def orchestration_config(cfg: dict) -> dict | None:
    """The `orchestration` block with defaults filled, or None when the config has none.

    User values override per key; each `tools.<tool>` entry is merged per field."""
    raw = cfg.get("orchestration")
    if not isinstance(raw, dict):
        return None
    merged = json.loads(json.dumps(ORCHESTRATION_DEFAULTS))
    for key in ("worktreeRoot", "branchPattern", "lockKind", "dir", "trackSessions"):
        if key in raw:
            merged[key] = raw[key]
    relay = raw.get("relay") if isinstance(raw.get("relay"), dict) else {}
    for key in ("at", "max", "handoffTimeout"):
        if key in relay:
            merged["relay"][key] = relay[key]
    if isinstance(relay.get("window"), dict):
        merged["relay"]["window"].update(relay["window"])
    if isinstance(raw.get("resources"), dict):
        merged["resources"] = dict(raw["resources"])
    tools = raw.get("tools") if isinstance(raw.get("tools"), dict) else {}
    for tool in ORCHESTRATION_TOOLS:
        if isinstance(tools.get(tool), dict):
            for field in ("command", "model", "ask"):
                if field in tools[tool]:
                    merged["tools"][tool][field] = tools[tool][field]
    return merged


TASK_CONTEXT_DEFAULTS = {"remindAt": 80000, "remindEvery": 60000}


def task_context_config(cfg: dict) -> dict | None:
    """The `taskContext` block with defaults filled, or None when the config has none: `dir` under the project, and the
    context sizes in tokens at which a session is reminded (`remindEvery` 0: never)."""
    raw = cfg.get("taskContext")
    if not isinstance(raw, dict):
        return None
    merged = {"dir": os.path.join(str(cfg.get("plansDir") or DEFAULTS["plansDir"]), "tasks"), **TASK_CONTEXT_DEFAULTS}
    if isinstance(raw.get("dir"), str) and raw["dir"].strip():
        merged["dir"] = raw["dir"].strip()
    for key in TASK_CONTEXT_DEFAULTS:
        if isinstance(raw.get(key), int) and not isinstance(raw[key], bool) and raw[key] >= 0:
            merged[key] = raw[key]
    return merged


def data_dir():
    """Per-machine state directory for the plugin."""
    path = os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(os.path.expanduser("~"), ".agentic-sdd-flow")
    os.makedirs(path, exist_ok=True)
    return path
