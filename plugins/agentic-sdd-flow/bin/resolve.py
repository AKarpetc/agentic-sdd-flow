#!/usr/bin/env python3
"""Resolve the active language pack, workflow roles, commands, and project extensions."""

import argparse
import difflib
import fnmatch
import glob
import json
import os
import re
import shlex
import sys

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))
import active_pack  # noqa: E402
import asf_config  # noqa: E402
import asf_models  # noqa: E402

PACK_TAG_RE = re.compile(r"<asf-pack\b([^>]*)/?>")
ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')

DEFAULT_PRIORITIES = {
    "dotnet": 40,
    "asf-dotnet": 40,
    "swift": 30,
    "asf-swift": 30,
    "python": 20,
    "asf-python": 20,
    "typescript": 10,
    "asf-typescript": 10,
}

CORE_FALLBACK_ROLES = {
    "implementer": "agentic-sdd-flow:implementer",
    "verifier": "agentic-sdd-flow:findings-verifier",
    "debugger": "agentic-sdd-flow:debugger",
    "planReviewer": "agentic-sdd-flow:plan-reviewer",
    "reconciler": "agentic-sdd-flow:evidence-reconciler",
}

REQUIRED_ROLES = ("implementer", "reviewer")
ALLOWED_EXTENSION_KEYS = set(asf_config.EXTENSION_KEYS)


def parse_pack_tags(text):
    """Extract `<asf-pack name=... version=... manifest=.../>` records from text."""
    results = []
    for match in PACK_TAG_RE.finditer(text or ""):
        attrs = dict(ATTR_RE.findall(match.group(1)))
        if "name" in attrs and "manifest" in attrs:
            results.append({
                "name": attrs["name"],
                "version": attrs.get("version", ""),
                "manifest": attrs["manifest"],
            })
    return results


def _load_manifest(path):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    data = dict(data)
    data["manifest"] = os.path.abspath(path)
    data["root"] = os.path.dirname(data["manifest"])
    return data


def discover_packs(packs_dir=None, tag_records=None):
    """Load pack manifests from tag records and/or a packs directory."""
    seen = {}
    for rec in tag_records or []:
        path = rec.get("manifest", "")
        if path and os.path.isfile(path):
            manifest = _load_manifest(path)
            manifest.setdefault("name", rec["name"])
            if rec.get("version"):
                manifest.setdefault("version", rec["version"])
            seen[manifest["name"]] = manifest
    if packs_dir and os.path.isdir(packs_dir):
        for entry in sorted(os.listdir(packs_dir)):
            candidate = os.path.join(packs_dir, entry, "pack.json")
            if os.path.isfile(candidate):
                manifest = _load_manifest(candidate)
                seen.setdefault(manifest["name"], manifest)
    return list(seen.values())


def _pack_priority(pack):
    if isinstance(pack.get("priority"), (int, float)):
        return pack["priority"]
    return DEFAULT_PRIORITIES.get(pack.get("name", ""), 0)


def _matches_pack(project_dir, pack, key="detect"):
    patterns = pack.get(key) or []
    if not patterns or not os.path.isdir(project_dir):
        return False
    entries = os.listdir(project_dir)
    for pattern in patterns:
        if "/" in pattern:  # a marker one level down, such as a package's `*/__init__.py`
            if glob.glob(os.path.join(project_dir, pattern)):
                return True
            continue
        for entry in entries:
            if fnmatch.fnmatch(entry, pattern):
                return True
    return False


def _short_name(name):
    return name[4:] if name.startswith("asf-") else name


def select_pack(project_dir, packs, forced_pack=None):
    """Select one pack or return (None, error_message)."""
    if forced_pack:
        wanted = forced_pack.strip()
        for pack in packs:
            if pack["name"] == wanted or _short_name(pack["name"]) == wanted:
                return pack, None
        available = ", ".join(sorted(p["name"] for p in packs)) or "none"
        return None, f"Requested pack '{wanted}' not found (available: {available})."

    matched = [pack for pack in packs if _matches_pack(project_dir, pack)]
    if not matched:  # `detectFallback` markers (a folder of bare scripts) count only when no pack claims the folder
        matched = [pack for pack in packs if _matches_pack(project_dir, pack, "detectFallback")]
    if not matched:
        return None, f"No language pack matched project directory '{project_dir}'."

    top_priority = max(_pack_priority(p) for p in matched)
    winners = [p for p in matched if _pack_priority(p) == top_priority]
    if len(winners) > 1:
        names = ", ".join(sorted(p["name"] for p in winners))
        return None, f"Ambiguous language pack detection at equal priority ({top_priority}): {names}. Pass --pack."
    return winners[0], None


def _covers(pack, path):
    """Whether one of the pack's `sourceGlobs` matches `path`; `**/` also matches a top-level file."""
    for pattern in pack.get("sourceGlobs") or []:
        if fnmatch.fnmatch(path, pattern) or (pattern.startswith("**/") and fnmatch.fnmatch(path, pattern[3:])):
            return True
    return False


def run_packs(pack, packs, files):
    """The selected pack, then every other known pack whose source files the task touches."""
    names = [pack["name"]]
    for other in sorted(packs, key=lambda p: p["name"]):
        if other["name"] not in names and any(_covers(other, path) for path in files):
            names.append(other["name"])
    return names


def mark_active(project_dir, run_id, packs, files):
    """Write the active-pack mark, or return exit 3 when a fresh mark names another run.

    The check and the write are not atomic: two runs starting at the same moment can both pass.
    """
    current = active_pack.read(project_dir)
    if current is not None and current["runId"] != run_id:
        release = " ".join(shlex.quote(part) for part in (
            "python3", os.path.abspath(__file__), "--project-dir", project_dir, "--clear-active", current["runId"]))
        print(f"another run {current['runId']} is in progress in {project_dir} (started {current.get('startedAt')}); "
              f"to release it: {release}", file=sys.stderr)
        return 3
    try:
        mark = active_pack.write(project_dir, run_id, packs, files)
    except OSError as error:
        print(f"cannot write the active-pack mark in {project_dir}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(mark, indent=2))
    return 0


def resolve_roles(pack, extensions):
    """Merge roles: repo extensions -> pack manifest -> core fallback; gapTests falls back to tests."""
    roles = dict(CORE_FALLBACK_ROLES)
    pack_roles = pack.get("roles") if isinstance(pack.get("roles"), dict) else {}
    for role, agent in pack_roles.items():
        if isinstance(agent, str) and agent.strip():
            roles[role] = agent.strip()
    for role, agent in (extensions.get("roles") or {}).items():
        if isinstance(agent, str) and agent.strip():
            roles[role] = agent.strip()
    if not roles.get("gapTests") and roles.get("tests"):
        roles["gapTests"] = roles["tests"]

    missing = [role for role in REQUIRED_ROLES if not roles.get(role)]
    if missing:
        return None, f"Missing required role agent(s): {', '.join(missing)}."
    return roles, None


def workflow_args(pack, roles, extensions, cfg):
    """The sdd workflow args that come from the pack, the repository config and the core, ready to spread into a call."""
    args = {
        "coreRoot": PLUGIN_ROOT,
        "packRoot": pack["root"],
        "roles": roles,
        "text": pack.get("workflowText") or {},
        "commands": pack.get("commands") or {},
    }
    ac_tag = pack.get("acTag")
    pattern = ac_tag.get("pattern") if isinstance(ac_tag, dict) else ac_tag
    if isinstance(pattern, str) and pattern:
        args["acTag"] = pattern
    if isinstance(pack.get("testGlobs"), list) and pack["testGlobs"]:
        args["testGlobs"] = pack["testGlobs"]
    if isinstance(pack.get("risk"), dict) and pack["risk"]:
        args["risk"] = pack["risk"]
    for source, key, target in ((pack, "maxParallel", "packMaxParallel"), (cfg, "maxParallel", "maxParallel"),
                                (cfg, "gateMinutes", "gateMinutes")):
        value = source.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            args[target] = value
    if cfg.get("models") and not asf_models.check(cfg["models"]):
        args["stages"] = {stage: asf_models.resolve(stage, cfg) for stage in asf_models.STAGES}
    if extensions.get("extraReviewers"):
        args["extensions"] = {"extraReviewers": extensions["extraReviewers"]}
    return args


def _list_objects(base_dir):
    """Return {name: kind} for skills, agents, and workflows under base_dir."""
    objects = {}
    skills_dir = os.path.join(base_dir, "skills")
    if os.path.isdir(skills_dir):
        for entry in os.listdir(skills_dir):
            if os.path.isfile(os.path.join(skills_dir, entry, "SKILL.md")):
                objects[entry] = "skill"
    agents_dir = os.path.join(base_dir, "agents")
    if os.path.isdir(agents_dir):
        for entry in os.listdir(agents_dir):
            if entry.endswith(".md") and os.path.isfile(os.path.join(agents_dir, entry)):
                objects[entry[:-3]] = "agent"
    wf_dir = os.path.join(base_dir, "workflows")
    if os.path.isdir(wf_dir):
        for entry in os.listdir(wf_dir):
            if entry.endswith(".js") and os.path.isfile(os.path.join(wf_dir, entry)):
                objects[entry[:-3]] = "workflow"
    return objects


def check_extensions(project_dir, raw_extensions, plugin_dirs, legacy_handoffs=None):
    """Validate extension keys and verify every referenced file/object exists."""
    errors = []
    if not isinstance(raw_extensions, dict):
        return ["Config key 'extensions' must be a JSON object."]

    for key in raw_extensions:
        if key not in ALLOWED_EXTENSION_KEYS:
            suggestion = difflib.get_close_matches(key, sorted(ALLOWED_EXTENSION_KEYS), n=1)
            hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
            errors.append(f"Unknown extensions key '{key}'.{hint}")

    local_objects = _list_objects(os.path.join(project_dir, ".claude"))
    plugin_objects = {name: _list_objects(path) for name, path in plugin_dirs.items()}

    def verify_ref(key_label, ref):
        if ":" in ref:
            plugin, obj_name = ref.split(":", 1)
            if plugin not in plugin_objects:
                known = sorted(plugin_objects)
                suggestion = difflib.get_close_matches(plugin, known, n=1)
                hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
                errors.append(f"extensions.{key_label}: plugin '{plugin}' is not enabled.{hint}")
                return
            if obj_name not in plugin_objects[plugin]:
                suggestion = difflib.get_close_matches(obj_name, sorted(plugin_objects[plugin]), n=1)
                hint = f" Did you mean '{plugin}:{suggestion[0]}'?" if suggestion else ""
                errors.append(f"extensions.{key_label}: '{ref}' not found.{hint}")
            return

        if ref not in local_objects:
            suggestion = difflib.get_close_matches(ref, sorted(local_objects), n=1)
            hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
            errors.append(f"extensions.{key_label}: '{ref}' not found under .claude/.{hint}")

    roles = raw_extensions.get("roles")
    if isinstance(roles, dict):
        for role_name, ref in roles.items():
            if isinstance(ref, str) and ref.strip():
                verify_ref(f"roles.{role_name}", ref.strip())

    handoffs = dict(legacy_handoffs or {})
    if isinstance(raw_extensions.get("handoffs"), dict):
        handoffs.update(raw_extensions["handoffs"])
    for key_name, ref in handoffs.items():
        if isinstance(ref, str) and ref.strip():
            verify_ref(f"handoffs.{key_name}", ref.strip())

    for list_key in ("extraReviewers", "onDone"):
        val = raw_extensions.get(list_key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    verify_ref(list_key, item.strip())

    for single_key in ("finalReview", "testing", "texts"):
        val = raw_extensions.get(single_key)
        if isinstance(val, str) and val.strip():
            verify_ref(single_key, val.strip())

    contracts = raw_extensions.get("contracts")
    if isinstance(contracts, list):
        for rel in contracts:
            if isinstance(rel, dict):
                errors += _check_scoped_contract(project_dir, rel)
                continue
            if not isinstance(rel, str) or not rel.strip():
                continue
            path = rel if os.path.isabs(rel) else os.path.join(project_dir, rel)
            if not os.path.isfile(path):
                errors.append(f"extensions.contracts: file '{rel}' does not exist.")

    return errors


def _check_scoped_contract(project_dir, entry):
    """Errors of one `{"path", "paths"}` entry of `extensions.contracts`."""
    errors = []
    rel = entry.get("path")
    if not isinstance(rel, str) or not rel.strip():
        errors.append("extensions.contracts: an entry with 'paths' needs a 'path' to the contract file.")
    elif os.path.isabs(rel):
        errors.append(f"extensions.contracts: path '{rel}' must be relative to the project.")
    elif not os.path.isfile(os.path.join(project_dir, rel)):
        errors.append(f"extensions.contracts: file '{rel}' does not exist.")
    if "paths" in entry:
        paths = entry["paths"]
        label = rel if isinstance(rel, str) else "?"
        if not isinstance(paths, list) or not all(isinstance(glob, str) and glob.strip() for glob in paths):
            errors.append(f"extensions.contracts: 'paths' of '{label}' must be a list of path globs.")
        elif not paths:
            errors.append(f"extensions.contracts: 'paths' of '{label}' is empty; "
                          "write the contract as a plain string to insert it always.")
    return errors


def _unknown_key_error(label, key, allowed):
    suggestion = difflib.get_close_matches(key, sorted(allowed), n=1)
    hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
    return f"Unknown {label} key '{key}'.{hint}"


def check_orchestration(raw):
    """Validate the `orchestration` block; an absent block is valid."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["Config key 'orchestration' must be a JSON object."]
    errors = []
    for key in raw:
        if key not in asf_config.ORCHESTRATION_DEFAULTS:
            errors.append(_unknown_key_error("orchestration", key, asf_config.ORCHESTRATION_DEFAULTS))

    tools = raw.get("tools")
    if tools is not None and not isinstance(tools, dict):
        errors.append("orchestration.tools must be a JSON object keyed by tool name.")
    for tool, entry in (tools.items() if isinstance(tools, dict) else ()):
        if tool not in asf_config.ORCHESTRATION_TOOLS:
            known = ", ".join(asf_config.ORCHESTRATION_TOOLS)
            errors.append(f"orchestration.tools: unknown tool '{tool}'; known tools are {known}.")
            continue
        if not isinstance(entry, dict):
            errors.append(f"orchestration.tools.{tool} must be a JSON object.")
            continue
        for field, value in entry.items():
            if field == "command":
                if not isinstance(value, str) or not value.strip():
                    errors.append(f"orchestration.tools.{tool}.command must be a non-empty string.")
            elif field == "model":
                if value is not None and not isinstance(value, str):
                    errors.append(f"orchestration.tools.{tool}.model must be a string or null.")
            else:
                errors.append(_unknown_key_error(f"orchestration.tools.{tool}", field, ("command", "model")))

    worktree_root = raw.get("worktreeRoot")
    if worktree_root is not None and not isinstance(worktree_root, str):
        errors.append("orchestration.worktreeRoot must be a string or null.")

    if "branchPattern" in raw:
        pattern = raw["branchPattern"]
        if not isinstance(pattern, str) or "{key}" not in pattern:
            errors.append("orchestration.branchPattern must be a string containing '{key}', e.g. 'feature/{key}'.")

    if "lockKind" in raw and (not isinstance(raw["lockKind"], str) or not raw["lockKind"].strip()):
        errors.append("orchestration.lockKind must be a non-empty string.")

    if "dir" in raw:
        directory = raw["dir"]
        if not isinstance(directory, str) or not directory.strip():
            errors.append("orchestration.dir must be a non-empty string.")
        elif os.path.isabs(directory):
            errors.append(f"orchestration.dir '{directory}' must be relative to the project root.")
    if "trackSessions" in raw and not isinstance(raw["trackSessions"], bool):
        errors.append("orchestration.trackSessions must be true or false.")
    if "relay" in raw:
        errors.extend(_check_relay(raw["relay"]))
    if "resources" in raw:
        errors.extend(_check_resources(raw["resources"]))
    return errors


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _check_resources(block):
    """Validate `orchestration.resources`: per-worker estimates, reserves, the worker limit and the guard."""
    if not isinstance(block, dict):
        return ["orchestration.resources must be a JSON object."]
    name = "orchestration.resources"
    errors = [_unknown_key_error(name, k, asf_config.RESOURCE_KEYS) for k in block if k not in asf_config.RESOURCE_KEYS]
    for key in ("workerMemoryGB", "workerCpus", "guardInterval", "guardCooldown"):
        if key in block and not (_number(block[key]) and block[key] > 0):
            errors.append(f"{name}.{key} must be a number above 0")
    for key in ("reserveMemory", "reserveCpu", "pauseBelow", "resumeAbove"):
        if key in block and not (_number(block[key]) and 0 <= block[key] <= 0.9):
            errors.append(f"{name}.{key} must be a number from 0 to 0.9")
    most = block.get("maxWorkers")
    if most is not None and (isinstance(most, bool) or not isinstance(most, int) or most < 1):
        errors.append(f"{name}.maxWorkers must be a whole number from 1 or null")
    if "warmup" in block and not re.fullmatch(r"[1-9]\d*\s*[smh]", str(block["warmup"]).strip().lower()):
        errors.append(f"{name}.warmup must look like 10m")
    nice = block.get("nice", 10)
    if isinstance(nice, bool) or not isinstance(nice, int) or not 0 <= nice <= 19:
        errors.append(f"{name}.nice must be a whole number from 0 to 19")
    low, high = block.get("pauseBelow", 0.10), block.get("resumeAbove", 0.20)
    if _number(low) and _number(high) and low >= high:
        errors.append(f"{name}.pauseBelow must be below resumeAbove")
    return errors


def _check_relay(relay):
    """Validate `orchestration.relay`: threshold, link limit, handoff timeout, windows by model."""
    if not isinstance(relay, dict):
        return ["orchestration.relay must be a JSON object."]
    errors = [_unknown_key_error("orchestration.relay", k, asf_config.RELAY_KEYS)
              for k in relay if k not in asf_config.RELAY_KEYS]
    at = relay.get("at", 0.7)
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at <= 0.95:
        errors.append("orchestration.relay.at must be a number from 0 to 0.95")
    most = relay.get("max", 5)
    if isinstance(most, bool) or not isinstance(most, int) or not 1 <= most <= 20:
        errors.append("orchestration.relay.max must be a whole number from 1 to 20")
    if not re.fullmatch(r"[1-9]\d*\s*[smh]", str(relay.get("handoffTimeout", "10m")).strip().lower()):
        errors.append("orchestration.relay.handoffTimeout must look like 10m")
    window = relay.get("window", {})
    if not isinstance(window, dict) or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0
                                           for v in window.values()):
        errors.append("orchestration.relay.window values must be whole numbers")
    return errors


HOSTS = ("antigravity",)
ANTIGRAVITY_KEYS = ("dir", "skills", "packRules", "agents")


def _str_list(value):
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def check_hosts(raw):
    """Validate the `hosts` block; an absent block is valid."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["Config key 'hosts' must be a JSON object keyed by host name."]
    errors = [f"hosts: unknown host '{name}'; known hosts are {', '.join(HOSTS)}." for name in raw if name not in HOSTS]
    agy = raw.get("antigravity")
    if agy is None:
        return errors
    if not isinstance(agy, dict):
        return errors + ["hosts.antigravity must be a JSON object."]
    errors += [_unknown_key_error("hosts.antigravity", key, ANTIGRAVITY_KEYS) for key in agy if key not in ANTIGRAVITY_KEYS]
    if "dir" in agy and (not isinstance(agy["dir"], str) or not agy["dir"].strip() or os.path.isabs(agy["dir"])):
        errors.append("hosts.antigravity.dir must be a relative directory, e.g. '.agents'.")
    skills = agy.get("skills", {})
    if not isinstance(skills, dict):
        errors.append("hosts.antigravity.skills must be a JSON object with 'paths' and 'exclude'.")
    else:
        errors += [_unknown_key_error("hosts.antigravity.skills", key, ("paths", "exclude"))
                   for key in skills if key not in ("paths", "exclude")]
        errors += [f"hosts.antigravity.skills.{key} must be a list of non-empty strings."
                   for key in ("paths", "exclude") if key in skills and not _str_list(skills[key])]
    if "packRules" in agy and not _str_list(agy["packRules"]):
        errors.append("hosts.antigravity.packRules must be a list of pack names, e.g. ['asf-dotnet'].")
    agents = agy.get("agents")
    if agents is not None:
        if not isinstance(agents, dict):
            errors.append("hosts.antigravity.agents must be a JSON object with 'plugin' and optional 'source'.")
        else:
            errors += [_unknown_key_error("hosts.antigravity.agents", key, ("plugin", "source"))
                       for key in agents if key not in ("plugin", "source")]
            if not isinstance(agents.get("plugin"), str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", agents["plugin"]):
                errors.append("hosts.antigravity.agents.plugin must be a plugin name in lower-case-with-dashes.")
            if "source" in agents and (not isinstance(agents["source"], str) or not agents["source"].strip()):
                errors.append("hosts.antigravity.agents.source must be a directory relative to the project.")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="Resolve pack, roles, commands, and extensions.")
    parser.add_argument("--project-dir", default=None, help="Target project directory (pack detection)")
    parser.add_argument("--config-dir", default=None,
                        help="Directory holding .claude/agentic-sdd-flow.json and the extensions "
                             "(default: the session's project root, found upward from --project-dir)")
    parser.add_argument("--pack", default=None, help="Force a specific pack name (e.g. dotnet or asf-dotnet)")
    parser.add_argument("--packs-dir", default=None, help="Directory containing pack subdirectories with pack.json")
    parser.add_argument("--pack-tag", action="append", default=[], help="Raw <asf-pack .../> tag string")
    parser.add_argument("--pack-tags-file", default=None, help="File containing <asf-pack .../> tags")
    parser.add_argument("--check", action="store_true", help="Validate extensions and orchestration and exit 2 on any error")
    parser.add_argument("--mark-active", metavar="RUN_ID", default=None,
                        help="Write the active-pack mark for this run instead of the resolve output; exit 3 when "
                             "another run holds a fresh mark")
    parser.add_argument("--mark-file", metavar="PATH", action="append", default=[],
                        help="A task file recorded in the mark (repeatable)")
    parser.add_argument("--clear-active", metavar="RUN_ID", default=None,
                        help="Remove the active-pack mark when it names this run, and exit 0")
    args = parser.parse_args(argv)

    project_dir = os.path.abspath(args.project_dir or asf_config.find_project_root())
    if args.clear_active:
        try:
            active_pack.clear(project_dir, args.clear_active)
        except OSError as error:
            print(f"cannot clear the active-pack mark in {project_dir}: {error}", file=sys.stderr)
        return 0
    config_dir = os.path.abspath(args.config_dir or asf_config.find_project_root(project_dir))
    cfg = asf_config.load_config(config_dir)
    extensions, warnings = asf_config.extensions_config(cfg)

    tag_text = "\n".join(args.pack_tag)
    if args.pack_tags_file and os.path.isfile(args.pack_tags_file):
        with open(args.pack_tags_file, encoding="utf-8") as handle:
            tag_text += "\n" + handle.read()
    tag_records = parse_pack_tags(tag_text)
    packs = discover_packs(packs_dir=args.packs_dir, tag_records=tag_records)

    plugin_dirs = {"agentic-sdd-flow": PLUGIN_ROOT}
    for pack in packs:
        plugin_dirs[pack["name"]] = pack["root"]

    if args.check:
        raw_ext = cfg.get("extensions", {})
        errors = check_extensions(config_dir, raw_ext, plugin_dirs, asf_config.legacy_handoffs(cfg))
        errors += check_orchestration(cfg.get("orchestration"))
        errors += check_hosts(cfg.get("hosts"))
        for warning in warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 2

    pack, err = select_pack(project_dir, packs, forced_pack=args.pack)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2

    roles, role_err = resolve_roles(pack, extensions)
    if role_err:
        print(f"ERROR: {role_err}", file=sys.stderr)
        return 2

    if args.mark_active:
        return mark_active(project_dir, args.mark_active, run_packs(pack, packs, args.mark_file), args.mark_file)

    result = {
        "pack": {
            "name": pack["name"],
            "version": pack.get("version", ""),
            "manifest": pack["manifest"],
            "root": pack["root"],
        },
        "coreRoot": PLUGIN_ROOT,
        "packRoot": pack["root"],
        "roles": roles,
        "commands": pack.get("commands") or {},
        "workflowText": pack.get("workflowText") or {},
        "extensions": extensions,
        "routing": asf_config.routing_policy(cfg),
        "workflowArgs": workflow_args(pack, roles, extensions, cfg),
        "warnings": warnings + [f"{text}: no stage follows the models block" for text in asf_models.check(cfg.get("models") or {})],
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
