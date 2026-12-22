"""Antigravity customizations generated from the project's Claude Code sources: skills.json, rules, subagents.

`.claude/` stays the only source. Rules become symlinks, pack rules generated copies, subagents a generated
Antigravity plugin; a manifest records every output so a later sync removes only what it wrote."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import asf_config

RULE_SPLIT_BYTES = 22_000
MANIFEST = ".asf-hosts.json"
TRIGGER_RE = re.compile(r"^trigger:\s*\S", re.M)
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)
CLAUDE_ONLY = (("Workflow", re.compile(r"\bWorkflow\s*\(|\bWorkflow tool\b|`Workflow`")), ("mcp__", re.compile(r"\bmcp__")),
               ("subagent_type", re.compile(r"\bsubagent_type\b")),
               ("${CLAUDE_PLUGIN_ROOT}", re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}")))
TOOL_MAP = {
    "Read": ["read_file"], "Grep": ["run_command"], "Glob": ["run_command"], "Bash": ["run_command", "manage_task"],
    "Write": ["write_file"], "Edit": ["edit_file"], "MultiEdit": ["edit_file"], "NotebookEdit": ["edit_file"],
    "WebSearch": ["search_web"], "WebFetch": ["search_web"],
}
DEFAULT_TOOLS = ["read_file", "edit_file", "write_file", "run_command", "manage_task", "search_web"]
DESCRIPTION_LIMIT = 400
MCP_TOOL_RE = re.compile(r"^mcp__([A-Za-z0-9_-]+?)__(.+)$")


@dataclass
class Output:
    """One generated file or symlink; `shown` is the path printed to people (project-relative or ~/...)."""

    kind: str
    path: Path
    shown: str
    content: str = ""
    target: str = ""

    def digest(self) -> str:
        data = self.target if self.kind == "symlink" else self.content
        return hashlib.sha256(f"{self.kind}:{data}".encode()).hexdigest()


@dataclass
class Plan:
    """Everything one sync writes, plus problems: errors stop the sync, warnings do not."""

    root: Path
    manifest: Path | None = None
    outputs: list[Output] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def file(self, shown: str) -> Output:
        """The output printed as `shown`; KeyError names the outputs there are."""
        for out in self.outputs:
            if out.shown == shown:
                return out
        raise KeyError(f"{shown} not in plan: {[o.shown for o in self.outputs]}")


@dataclass
class SkillProblem:
    name: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def shown_path(path: Path, root: Path) -> str:
    """The path relative to the project, else to the home directory with ~/, else absolute."""
    home = Path.home()
    for base, prefix in ((root, "~/" if root == home else ""), (home, "~/")):
        try:
            return prefix + path.relative_to(base).as_posix()
        except ValueError:
            continue
    return str(path)


def frontmatter(text: str) -> tuple[str | None, str]:
    """(frontmatter block without the --- lines or None, body)."""
    match = FRONTMATTER_RE.match(text)
    return (match.group(1), text[match.end():]) if match else (None, text)


def field_value(block: str, name: str) -> str | None:
    """A top-level scalar of a frontmatter block, folded across its indented continuation lines."""
    match = re.search(rf"^{name}:[ \t]*(.*(?:\n[ \t]+.*)*)", block, re.M)
    if not match:
        return None
    value = " ".join(line.strip() for line in match.group(1).splitlines()).strip()
    return value.strip("\"'") or None


def check_skills(skills_dir: Path) -> list[SkillProblem]:
    """Skills Antigravity would skip (errors) or that lean on Claude-only tools without a fallback (warnings)."""
    problems = []
    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        folder = skill_md.parent.name
        text = skill_md.read_text(encoding="utf-8")
        block, body = frontmatter(text)
        problem = SkillProblem(folder)
        if block is None:
            problem.errors.append("no YAML frontmatter: Antigravity skips the skill")
        else:
            name = field_value(block, "name")
            if name != folder:
                problem.warnings.append(f"name '{name}' must equal the folder name '{folder}' (Agent Skills spec)")
            if not field_value(block, "description"):
                problem.errors.append("empty description: Antigravity skips the skill")
        if "antigravity" not in text.lower():
            used = [label for label, pattern in CLAUDE_ONLY if pattern.search(body)]
            if used:
                problem.warnings.append(f"uses Claude-only {', '.join(used)} with no Antigravity fallback")
        if problem.errors or problem.warnings:
            problems.append(problem)
    return problems


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _host_config(root: Path) -> tuple[dict, dict | None]:
    cfg = asf_config.load_config(str(root))
    hosts = _dict(cfg.get("hosts"))
    host = hosts.get("antigravity")
    return cfg, host if isinstance(host, dict) else None


def _skills(plan: Plan, host: dict, base: Path) -> None:
    skills = _dict(host.get("skills"))
    configured = sorted(set(skills.get("exclude") or []))
    entries = []
    for rel in skills.get("paths") or [".claude/skills"]:
        directory = plan.root / rel
        if not directory.is_dir():
            continue
        problems = check_skills(directory)
        for p in problems:
            for message in p.errors + p.warnings:
                plan.warnings.append(f"{rel}/{p.name}: {message}")
        broken = {p.name for p in problems if p.errors}
        entries.append({"path": rel, "exclude": sorted(set(configured) | broken)})
    if entries:
        plan.outputs.append(Output("file", base / "skills.json", shown_path(base / "skills.json", plan.root),
                                   json.dumps({"entries": entries}, indent=2) + "\n"))


def _rule_sources(root: Path, cfg: dict) -> list[Path]:
    sources = sorted((root / ".claude" / "rules").glob("*.md"))
    extra = [cfg.get("overlayContract")] if isinstance(cfg.get("overlayContract"), str) else []
    extensions = _dict(cfg.get("extensions"))
    for entry in extensions.get("contracts") or []:
        extra.append(entry if isinstance(entry, str) else entry.get("path") if isinstance(entry, dict) else None)
    for rel in extra:
        if rel and (root / rel).is_file() and (root / rel).resolve() not in {s.resolve() for s in sources}:
            sources.append(root / rel)
    return sources


def missing_trigger(path: Path) -> bool:
    block, _ = frontmatter(path.read_text(encoding="utf-8"))
    return block is None or not TRIGGER_RE.search(block)


def fix_rules(root: Path) -> list[Path]:
    """Adds `trigger: always_on` to every project rule without a trigger; returns the files it changed."""
    cfg = asf_config.load_config(str(root))
    changed = []
    for path in _rule_sources(root, cfg):
        if not missing_trigger(path):
            continue
        text = path.read_text(encoding="utf-8")
        if FRONTMATTER_RE.match(text):
            text = "---\ntrigger: always_on\n" + text[len("---\n"):]
        else:
            text = "---\ntrigger: always_on\n---\n\n" + text
        path.write_text(text, encoding="utf-8")
        changed.append(path)
    return changed


def _rules(plan: Plan, cfg: dict, base: Path) -> None:
    rules_dir = base / "rules"
    seen: dict[str, Path] = {}
    for src in _rule_sources(plan.root, cfg):
        rel = shown_path(src, plan.root)
        size = src.stat().st_size
        if size > RULE_SPLIT_BYTES:
            plan.errors.append(f"{rel}: {size} bytes, over {RULE_SPLIT_BYTES}; split it into parts of up to "
                               "20 KB (Antigravity truncates a rule at 24 000 bytes)")
        if missing_trigger(src):
            plan.errors.append(f"{rel}: no `trigger` in its frontmatter, so Antigravity skips it; "
                               "`asf-hosts sync --fix` adds `trigger: always_on`")
        if src.name in seen:
            plan.errors.append(f"{rel}: same file name as {shown_path(seen[src.name], plan.root)}")
            continue
        seen[src.name] = src
        link = rules_dir / src.name
        plan.outputs.append(Output("symlink", link, shown_path(link, plan.root),
                                   target=os.path.relpath(src, rules_dir)))


def find_pack_root(core_root: Path, name: str) -> Path | None:
    """The pack beside the core: plugins/<name> in a repository or marketplace, the newest cached version otherwise."""
    sibling = core_root.parent / name
    if (sibling / "rules").is_dir():
        return sibling
    cached = core_root.parent.parent / name
    newest = _newest(cached) if cached.is_dir() else None
    if newest is not None and (newest / "rules").is_dir():
        return newest
    return None


def _version(plugin_root: Path) -> str:
    for manifest in (plugin_root / "pack.json", plugin_root / ".claude-plugin" / "plugin.json"):
        try:
            return str(json.loads(manifest.read_text(encoding="utf-8")).get("version") or "")
        except (OSError, ValueError):
            continue
    return ""


def _pack_rule(src: Path, origin: str, always: bool, links: dict[str, str]) -> str:
    block, body = frontmatter(src.read_text(encoding="utf-8"))
    for old, new in links.items():
        body = body.replace(f"]({old}", f"]({new}")
    heading = next((line[2:].strip() for line in body.splitlines() if line.startswith("# ")), src.stem)
    lines = [] if block is None else [line for line in block.splitlines() if line.strip()]
    if not block or not TRIGGER_RE.search(block):
        lines.insert(0, "trigger: always_on" if always else "trigger: model_decision")
        if not always and not any(line.startswith("description:") for line in lines):
            lines.insert(1, f"description: {heading} — the full text; its rules contract is always on")
    note = f"<!-- Generated by asf-hosts from {origin}; edit the source, not this copy. -->"
    return "---\n" + "\n".join(lines) + "\n---\n\n" + note + "\n\n" + body.lstrip("\n")


def _pack_rules(plan: Plan, host: dict, core_root: Path, base: Path) -> None:
    packs = [p for p in host.get("packRules") or [] if isinstance(p, str)]
    if not packs:
        return
    rules_dir = base / "rules"
    core = core_root / "rules" / "CORE-CONTRACT.md"
    if core.is_file():
        out = rules_dir / "asf-core-contract.md"
        origin = f"agentic-sdd-flow {_version(core_root)}".strip() + " (rules/CORE-CONTRACT.md)"
        plan.outputs.append(Output("file", out, shown_path(out, plan.root), _pack_rule(core, origin, True, {})))
    for pack in packs:
        root = find_pack_root(core_root, pack)
        if root is None:
            plan.errors.append(f"hosts.antigravity.packRules: pack '{pack}' not found beside {core_root}")
            continue
        files = sorted((root / "rules").glob("*.md"))
        names = {f.name: f"{pack}-{f.stem.lower()}.md" for f in files}
        version = _version(root)
        for src in files:
            out = rules_dir / names[src.name]
            origin = f"{pack} {version}".strip() + f" (rules/{src.name})"
            always = src.name == "RULES-CONTRACT.md"
            plan.outputs.append(Output("file", out, shown_path(out, plan.root), _pack_rule(src, origin, always, names)))


def map_tools(raw: str | None) -> tuple[list[str], dict[str, list[str]]]:
    """Antigravity tool names for a Claude `tools:` list, and the MCP tools it names, by server."""
    if not raw:
        return list(DEFAULT_TOOLS), {}
    native: list[str] = []
    mcp: dict[str, list[str]] = {}
    for item in (t.strip() for t in raw.split(",")):
        match = MCP_TOOL_RE.match(item)
        if match:
            mcp.setdefault(match.group(1), []).append(match.group(2))
            mapped = ["call_mcp_tool"]
        else:
            mapped = TOOL_MAP.get(item, [])
        native.extend(m for m in mapped if m not in native)
    return native, mcp


def _agent_note(mcp: dict[str, list[str]], writes: bool) -> str:
    parts = []
    for server, tools in mcp.items():
        examples = ", ".join(f"`{t}`" for t in tools[:6])
        parts.append(f'Call `mcp__{server}__<tool>` via `call_mcp_tool` with `ServerName: "{server}"` and '
                     f'`ToolName: "<tool>"` (e.g., {examples}; schemas live in '
                     f"`~/.gemini/antigravity/mcp/{server}/<tool>.json`).")
    native = "`read_file`, `write_file` and `run_command`" if writes else "`read_file` and `run_command` (e.g. `rg`, `git`)"
    parts.append(f"Use {native} instead of Claude's `Read`/`Grep`/`Glob`/`Bash`.")
    return f"> **Antigravity environment note:** {' '.join(parts)}\n\n"


def short_description(text: str, limit: int = DESCRIPTION_LIMIT) -> str:
    """The leading whole sentences of `text` within `limit` characters; Antigravity drops the longest first."""
    kept = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        candidate = f"{kept} {sentence}".strip()
        if len(candidate) > limit:
            break
        kept = candidate
    return kept or text[:limit - 1].rsplit(" ", 1)[0] + "…"


def convert_agent(text: str) -> tuple[str, str]:
    """(name, Antigravity subagent text) for a Claude subagent; ValueError when it cannot be converted."""
    block, body = frontmatter(text)
    if block is None:
        raise ValueError("no YAML frontmatter")
    name = field_value(block, "name")
    desc = re.search(r"^description:.*(?:\n[ \t]+.*)*", block, re.M)
    if not name or not desc or not field_value(block, "description"):
        raise ValueError("needs `name` and `description` in its frontmatter")
    native, mcp = map_tools(field_value(block, "tools"))
    full = field_value(block, "description") or ""
    description = desc.group(0).rstrip() if len(full) <= DESCRIPTION_LIMIT else \
        "description: " + json.dumps(short_description(full), ensure_ascii=False)
    head = (f"---\nname: {name}\n{description}\nsubagent: true\nmainAgent: false\n"
            f"tools: [{', '.join(native)}]\n---\n\n")
    return name, head + _agent_note(mcp, "write_file" in native) + body.lstrip("\n")


def _agents(plan: Plan, host: dict) -> None:
    agents = _dict(host.get("agents"))
    if not agents.get("plugin"):
        return
    plugin = str(agents["plugin"])
    source = plan.root / str(agents.get("source") or ".claude/agents")
    target = Path.home() / ".gemini" / "config" / "plugins" / plugin
    for src in sorted(source.glob("*.md")):
        try:
            _, converted = convert_agent(src.read_text(encoding="utf-8"))
        except ValueError as exc:
            plan.errors.append(f"{shown_path(src, plan.root)}: {exc}")
            continue
        out = target / "agents" / src.name
        plan.outputs.append(Output("file", out, shown_path(out, plan.root), converted))
    manifest = {"name": plugin, "displayName": plugin, "version": "1.0.0",
                "description": f"Subagents generated by asf-hosts from {shown_path(source, plan.root)}; "
                               "edit the sources there, not these copies."}
    out = target / "plugin.json"
    plan.outputs.append(Output("file", out, shown_path(out, plan.root), json.dumps(manifest, indent=2) + "\n"))


def plan(root: Path, core_root: Path) -> Plan:
    """What `sync` would write for the project; empty when it has no `hosts.antigravity` block."""
    root = Path(root).resolve()
    result = Plan(root)
    cfg, host = _host_config(root)
    if host is None:
        return result
    base = root / str(host.get("dir") or ".agents")
    result.manifest = base / MANIFEST
    _skills(result, host, base)
    _rules(result, cfg, base)
    _pack_rules(result, host, Path(core_root), base)
    _agents(result, host)
    return result


def _load_manifest(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in (data.get("outputs") or {}).items()}


def _current(path: Path, kind: str) -> str | None:
    """The digest of what is on disk at `path` as an output of `kind`, or None when nothing matching is there."""
    if kind == "symlink":
        return Output("symlink", path, "", target=os.readlink(path)).digest() if path.is_symlink() else None
    if path.is_symlink() or not path.is_file():
        return None
    return Output("file", path, "", path.read_text(encoding="utf-8")).digest()


def drift(p: Plan) -> list[str]:
    """What differs between the plan and the disk, one line each; empty when in sync."""
    recorded = _load_manifest(p.manifest)
    lines = [f"{o.shown}: {'missing' if not (o.path.exists() or o.path.is_symlink()) else 'differs'}"
             for o in p.outputs if _current(o.path, o.kind) != o.digest()]
    wanted = {str(o.path) for o in p.outputs}
    lines += [f"{shown_path(Path(path), p.root)}: no longer generated" for path in recorded
              if path not in wanted and (Path(path).exists() or Path(path).is_symlink())]
    return lines


def apply(p: Plan) -> tuple[list[str], list[str], list[str]]:
    """Writes the plan; (written, removed, conflicts). Nothing is written when there are errors or conflicts."""
    if p.errors or p.manifest is None:
        return [], [], []
    manifest = p.manifest
    recorded = _load_manifest(manifest)
    conflicts = []
    for o in p.outputs:
        exists = o.path.exists() or o.path.is_symlink()
        current = _current(o.path, o.kind) if exists else None
        if exists and str(o.path) not in recorded and current != o.digest():
            conflicts.append(f"{o.shown}: exists and was not generated by asf-hosts; move it away or merge it "
                             "into the source")
    if conflicts:
        return [], [], conflicts
    written = []
    for o in p.outputs:
        if _current(o.path, o.kind) == o.digest():
            continue
        o.path.parent.mkdir(parents=True, exist_ok=True)
        if o.path.is_symlink() or o.path.exists():
            o.path.unlink()
        if o.kind == "symlink":
            o.path.symlink_to(o.target)
        else:
            o.path.write_text(o.content, encoding="utf-8")
        written.append(o.shown)
    wanted = {str(o.path): o.digest() for o in p.outputs}
    removed = []
    for path, digest in recorded.items():
        target = Path(path)
        if path in wanted or not (target.exists() or target.is_symlink()):
            continue
        kind = "symlink" if target.is_symlink() else "file"
        if _current(target, kind) == digest:
            target.unlink()
            removed.append(shown_path(target, p.root))
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"outputs": wanted}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return written, removed, []


def plugin_roots(core_root: Path) -> dict[str, Path]:
    """The core and its packs: siblings in a repository or marketplace, the newest cached versions otherwise."""
    core_root = Path(core_root)
    if core_root.name == "agentic-sdd-flow":
        found = {d.name: d for d in core_root.parent.iterdir() if d.is_dir()}
    else:
        found = {d.name: v for d in core_root.parent.parent.iterdir() if d.is_dir() and (v := _newest(d))}
        found["agentic-sdd-flow"] = core_root
    return {n: r for n, r in sorted(found.items()) if n == "agentic-sdd-flow" or n.startswith("asf-")}


def _newest(plugin_dir: Path) -> Path | None:
    """The highest version directory of a cached plugin."""
    versions = [d for d in plugin_dir.iterdir() if d.is_dir()]
    return max(versions, key=lambda d: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", d.name)]) if versions else None


def stable_root(name: str, root: Path) -> Path:
    """The marketplace checkout of the plugin when there is one: its path survives version updates."""
    market = Path.home() / ".claude" / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / name
    return market if market.is_dir() else root


GLOBAL_CONFIG = Path(".agentic-sdd-flow") / "antigravity.json"


def global_selection() -> dict[str, list[str]] | None:
    """The plugin skills and subagents to show Antigravity, from ~/.agentic-sdd-flow/antigravity.json; None without it."""
    try:
        data = json.loads((Path.home() / GLOBAL_CONFIG).read_text(encoding="utf-8"))
    except OSError:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"~/{GLOBAL_CONFIG}: expected an object with 'skills' and 'agents' lists")
    return {key: [str(v) for v in data.get(key) or []] for key in ("skills", "agents", "userSkills")}


def plan_global(core_root: Path) -> Plan:
    """Antigravity's user-level view of the selected plugin skills and subagents; skills are pointed at, not copied."""
    config = Path.home() / ".gemini" / "config"
    result = Plan(Path.home())
    selection = global_selection()
    if selection is None:
        return result
    result.manifest = config / MANIFEST
    wanted_skills, wanted_agents = set(selection["skills"]), set(selection["agents"])
    entries, found = [], set()
    agents_dir = config / "plugins" / "agentic-sdd-flow" / "agents"
    for name, root in plugin_roots(core_root).items():
        source = stable_root(name, root)
        skills = source / "skills"
        present = sorted(d.name for d in skills.glob("*") if (d / "SKILL.md").is_file() and d.name in wanted_skills)
        if present:
            broken = set()
            for p in check_skills(skills):
                if p.name not in present:
                    continue
                broken |= {p.name} if p.errors else set()
                for message in p.errors + p.warnings:
                    result.warnings.append(f"{name}/skills/{p.name}: {message}")
            keep = [s for s in present if s not in broken]
            found |= set(present)
            if keep:
                entries.append({"path": str(skills), "include_only": keep})
        for src in sorted((source / "agents").glob("*.md")):
            if src.stem not in wanted_agents:
                continue
            found.add(src.stem)
            try:
                _, converted = convert_agent(src.read_text(encoding="utf-8"))
            except ValueError as exc:
                result.warnings.append(f"{name}/agents/{src.name}: {exc} (left out)")
                continue
            out = agents_dir / src.name
            result.outputs.append(Output("file", out, shown_path(out, result.root), converted))
    personal = Path.home() / ".claude" / "skills"
    mine = [s for s in selection["userSkills"] if (personal / s / "SKILL.md").is_file()]
    broken = {p.name for p in check_skills(personal) if p.errors} if mine else set()
    found |= set(mine)
    wanted_skills |= set(selection["userSkills"])
    if [s for s in mine if s not in broken]:
        entries.append({"path": "~/.claude/skills", "include_only": sorted(s for s in mine if s not in broken)})
    rules_dir = agents_dir.parent / "rules"
    for src in sorted((Path.home() / ".claude" / "rules").glob("*.md")):
        if missing_trigger(src):
            result.errors.append(f"~/.claude/rules/{src.name}: no `trigger` in its frontmatter, so Antigravity skips it")
        if src.stat().st_size > RULE_SPLIT_BYTES:
            result.errors.append(f"~/.claude/rules/{src.name}: over {RULE_SPLIT_BYTES} bytes; split it")
        link = rules_dir / src.name
        result.outputs.append(Output("symlink", link, shown_path(link, result.root),
                                     target=os.path.relpath(src, rules_dir)))
    for missing in sorted((wanted_skills | wanted_agents) - found):
        result.warnings.append(f"~/{GLOBAL_CONFIG}: '{missing}' is not a skill or subagent of the installed plugins")
    if entries:
        out = config / "skills.json"
        result.outputs.append(Output("file", out, shown_path(out, result.root),
                                     json.dumps({"entries": entries}, indent=2) + "\n"))
    # The hub and shared memory for every Antigravity session, launched from the plugin's stable checkout.
    hub = stable_root("agentic-sdd-flow", Path(core_root)) / "scripts" / "asf-hub.py"
    out = agents_dir.parent / "mcp_config.json"
    result.outputs.append(Output("file", out, shown_path(out, result.root), json.dumps(
        {"mcpServers": {"asf-hub": {"command": "python3", "args": [str(hub), "mcp"],
                                    "env": {"ASF_HUB_TOOL": "antigravity"}}}}, indent=2) + "\n"))
    if any(o.path.parent in (agents_dir, rules_dir, agents_dir.parent) for o in result.outputs):
        manifest = {"name": "agentic-sdd-flow", "displayName": "agentic-sdd-flow", "version": "1.0.0",
                    "description": "Subagents, personal rules and the asf-hub MCP server generated by asf-hosts from the installed agentic-sdd-flow plugins and ~/.claude/rules."}
        out = agents_dir.parent / "plugin.json"
        result.outputs.append(Output("file", out, shown_path(out, result.root), json.dumps(manifest, indent=2) + "\n"))
    return result
