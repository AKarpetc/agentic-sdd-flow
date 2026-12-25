"""Structural lint of the marketplace: the core and the .NET pack — manifests, hooks, agents, skills, rules, workflows."""

import glob
import json
import os
import re
import shutil
import subprocess
import unittest

import _paths

ROOT = _paths.REPO_ROOT
CORE = _paths.CORE_ROOT
DOTNET = _paths.DOTNET_ROOT
PLUGINS = _paths.PLUGIN_ROOTS
NAVIGATOR_TOOLS = {
    "detect_antipatterns", "detect_circular_dependencies", "find_callers", "find_dead_code",
    "find_implementations", "find_overrides", "find_references", "find_symbol", "get_dependency_graph",
    "get_di_registrations", "get_diagnostics", "get_endpoint_map", "get_file_outline", "get_nuget_packages",
    "get_project_graph", "get_public_api", "get_symbol_detail", "get_symbol_source", "get_test_coverage_map",
    "get_type_hierarchy",
}
HOOK_EVENTS = {"SessionStart", "SubagentStart", "SubagentStop", "UserPromptSubmit", "PostToolUse", "PreToolUse", "Stop",
               "StopFailure", "Notification", "Interrupt", "SessionEnd", "PostToolUseFailure", "PreCompact", "PostCompact"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def frontmatter(path):
    text = read(path)
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, text
    block = text[4:end]
    fields = {}
    for match in re.finditer(r"^([A-Za-z_-]+):[ \t]*(.*)$", block, re.MULTILINE):
        key, value = match.group(1), match.group(2).strip()
        if value in (">", ">-", "|", "|-", ""):
            tail = block[match.end():]
            value = " ".join(line.strip() for line in tail.splitlines() if line.startswith((" ", "\t")))
        fields[key] = value
    return fields, text[end + 5:]


def markdown_files(*subdirs):
    files = []
    for sub in subdirs:
        for plugin in PLUGINS:
            files += glob.glob(os.path.join(plugin, sub, "*.md"))
    return sorted(files)


def plugin_path(*parts):
    """The one plugin that ships parts (e.g. "agents", "debugger.md")."""
    hits = [os.path.join(p, *parts) for p in PLUGINS if os.path.exists(os.path.join(p, *parts))]
    assert len(hits) == 1, (parts, hits)
    return hits[0]


def names(plugin, sub, suffix=""):
    folder = os.path.join(plugin, sub)
    if not os.path.isdir(folder):
        return set()
    return {e[:-len(suffix)] if suffix else e for e in os.listdir(folder)
            if (e.endswith(suffix) if suffix else os.path.isdir(os.path.join(folder, e)))}


class Manifests(unittest.TestCase):
    def manifest(self, plugin):
        return json.loads(read(os.path.join(plugin, ".claude-plugin", "plugin.json")))

    def test_marketplace_lists_both_plugins_at_their_versions(self):
        market = json.loads(read(os.path.join(ROOT, ".claude-plugin", "marketplace.json")))
        self.assertEqual(market["name"], "agentic-sdd-flow")
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".claude-plugin", "plugin.json")), "the root is a marketplace, not a plugin")
        entries = {p["name"]: p for p in market["plugins"]}
        self.assertEqual(set(entries), {"agentic-sdd-flow", "asf-dotnet", "asf-typescript", "asf-python", "asf-swift",
                                        "asf-console"})
        for plugin in PLUGINS:
            manifest = self.manifest(plugin)
            with self.subTest(plugin=manifest["name"]):
                self.assertEqual(entries[manifest["name"]]["source"], "./plugins/%s" % os.path.basename(plugin))
                self.assertEqual(entries[manifest["name"]]["version"], manifest["version"])
                self.assertEqual(os.path.basename(plugin), manifest["name"])

    def test_the_pack_depends_on_the_core_and_ships_its_manifest(self):
        self.assertEqual(self.manifest(DOTNET).get("dependencies"), ["agentic-sdd-flow"])
        self.assertNotIn("dependencies", self.manifest(CORE))
        pack = json.loads(read(os.path.join(DOTNET, "pack.json")))
        self.assertEqual(pack["name"], "asf-dotnet")
        self.assertEqual(pack["version"], self.manifest(DOTNET)["version"])
        dotnet_agents = names(DOTNET, "agents", ".md")
        for role, agent in pack["roles"].items():
            with self.subTest(role=role):
                plugin, name = agent.split(":", 1)
                self.assertEqual(plugin, "asf-dotnet")
                self.assertIn(name, dotnet_agents)
        for role in ("implementer", "reviewer", "tests"):
            self.assertIn(role, pack["roles"])
        plugin, skill = pack["entrySkill"].split(":", 1)
        self.assertEqual(plugin, "asf-dotnet")
        self.assertTrue(os.path.isfile(os.path.join(DOTNET, "skills", skill, "SKILL.md")))

    def test_the_core_ships_no_dotnet_named_agent_or_skill(self):
        dotnet_named = {n for n in names(CORE, "agents", ".md") | names(CORE, "skills") | names(CORE, "workflows", ".js")
                        if "dotnet" in n or "csharp" in n or n.startswith(("ef-", "tsql", "roslyn"))}
        self.assertEqual(dotnet_named, set())

    def test_core_workflows_carry_no_language_specific_wording(self):
        for name in names(CORE, "workflows", ".js"):
            text = read(os.path.join(CORE, "workflows", name + ".js"))
            found = re.findall(r"dotnet|roslyn|nuget|\.slnx?\b|csproj|xunit|MediatR", text, re.IGNORECASE)
            self.assertEqual(found, [], name)

    def test_workflow_bodies_do_not_read_meta(self):
        """The Workflow runtime lifts `export const meta` out of the script; reading it in the body throws."""
        for plugin in (CORE, DOTNET):
            for name in names(plugin, "workflows", ".js"):
                text = read(os.path.join(plugin, "workflows", name + ".js"))
                self.assertEqual(re.findall(r"\bmeta\.", text), [], name)

    def test_the_pack_alias_carries_the_pack_workflow_text(self):
        pack = json.loads(read(os.path.join(DOTNET, "pack.json")))
        self.assertTrue({"review", "scopedReview", "contextSources", "testRun"} <= set(pack["workflowText"]))
        alias = read(os.path.join(DOTNET, "workflows", "dotnet-sdd.js"))
        self.assertIn("const PACK_TEXT = " + json.dumps(pack["workflowText"], indent=2, ensure_ascii=False), alias)

    def test_no_name_is_shipped_by_both_plugins(self):
        for sub, suffix in (("agents", ".md"), ("skills", ""), ("workflows", ".js")):
            with self.subTest(kind=sub):
                self.assertEqual(names(CORE, sub, suffix) & names(DOTNET, sub, suffix), set())

    def hooks(self, plugin):
        return json.loads(read(os.path.join(plugin, "hooks", "hooks.json")))["hooks"]

    def test_hooks_reference_existing_scripts(self):
        expected = {
            CORE: {"SessionStart", "SubagentStart", "SubagentStop", "UserPromptSubmit", "PreToolUse", "PostToolUse",
                   "PostToolUseFailure", "Notification", "Stop", "StopFailure", "Interrupt", "SessionEnd", "PreCompact",
                   "PostCompact"},
            DOTNET: {"SessionStart", "SubagentStart", "UserPromptSubmit", "PostToolUse", "PreToolUse"},
        }
        for plugin, events in expected.items():
            hooks = self.hooks(plugin)
            with self.subTest(plugin=os.path.basename(plugin)):
                self.assertTrue(set(hooks) <= HOOK_EVENTS, set(hooks))
                self.assertEqual(set(hooks), events)
                for groups in hooks.values():
                    for group in groups:
                        for hook in group["hooks"]:
                            self.assertEqual(hook["type"], "command")
                            match = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\"\s]+)", hook["command"])
                            self.assertIsNotNone(match, hook["command"])
                            self.assertTrue(os.path.isfile(os.path.join(plugin, match.group(1))), match.group(1))
        core, dotnet = self.hooks(CORE), self.hooks(DOTNET)
        self.assertEqual(dotnet["PostToolUse"][0]["matcher"], "Write|Edit|MultiEdit|NotebookEdit")
        self.assertEqual(core["PreToolUse"][0]["matcher"], ".*")
        self.assertIn("mcp__plugin_asf-dotnet_cwm-roslyn-navigator__", dotnet["PreToolUse"][0]["matcher"])
        self.assertTrue(all("agent-pulse.py" in h["command"] for h in core["SubagentStop"][0]["hooks"]))
        self.assertIn("inject-rules.py", core["SessionStart"][0]["hooks"][0]["command"])
        self.assertIn("inject-pack.py", dotnet["SessionStart"][0]["hooks"][0]["command"])

    def test_subagent_stop_hook_has_time_to_read_a_large_transcript(self):
        hooks = self.hooks(CORE)
        self.assertEqual([h["timeout"] for h in hooks["SubagentStop"][0]["hooks"]], [15])
        others = [h["timeout"] for event, groups in hooks.items() if event != "SubagentStop"
                  for group in groups for h in group["hooks"] if "agent-pulse.py" in h["command"]]
        self.assertEqual(others, [5, 5])

    def test_mcp_servers_resolve(self):
        core = json.loads(read(os.path.join(CORE, ".mcp.json")))["mcpServers"]
        dotnet = json.loads(read(os.path.join(DOTNET, ".mcp.json")))["mcpServers"]
        self.assertEqual(set(core), {"asf-hub", "postgres-mcp", "mssql-mcp"})
        self.assertEqual(set(dotnet), {"cwm-roslyn-navigator"})
        navigator = dotnet["cwm-roslyn-navigator"]["command"]
        self.assertTrue(navigator.startswith("${CLAUDE_PLUGIN_ROOT}/"))
        self.assertTrue(os.access(os.path.join(DOTNET, navigator.split("}/", 1)[1]), os.X_OK))
        for name in ("postgres-mcp", "mssql-mcp"):
            env_values = " ".join(core[name]["env"].values())
            self.assertIn("${ASF_", env_values, "%s must be configured through ASF_* variables" % name)

    def test_executables_are_executable(self):
        for plugin in PLUGINS:
            for path in glob.glob(os.path.join(plugin, "bin", "*")):
                if os.path.isfile(path):
                    self.assertTrue(os.access(path, os.X_OK), path)

    def test_every_plugin_carries_the_licence_and_notices(self):
        for plugin in PLUGINS:
            for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                with self.subTest(plugin=os.path.basename(plugin), file=name):
                    self.assertEqual(read(os.path.join(plugin, name)), read(os.path.join(ROOT, name)))


class Agents(unittest.TestCase):
    agents = markdown_files("agents")

    def test_agents_exist(self):
        self.assertGreaterEqual(len(self.agents), 20)

    def test_frontmatter_is_complete_and_named_after_the_file(self):
        for path in self.agents:
            with self.subTest(agent=os.path.basename(path)):
                fields, body = frontmatter(path)
                self.assertIsNotNone(fields, "missing frontmatter")
                self.assertEqual(fields.get("name"), os.path.basename(path)[:-3])
                self.assertTrue(fields.get("description"), "missing description")
                self.assertTrue(fields.get("tools"), "missing tools")
                self.assertTrue(body.strip(), "empty body")

    def test_agents_cannot_dispatch_other_agents(self):
        for path in self.agents:
            with self.subTest(agent=os.path.basename(path)):
                fields, _ = frontmatter(path)
                tools = {tool.strip() for tool in fields["tools"].split(",")}
                self.assertFalse(tools & {"Agent", "Task", "Workflow"}, tools)

    def test_roslyn_tools_exist_on_the_navigator(self):
        for path in self.agents:
            with self.subTest(agent=os.path.basename(path)):
                fields, _ = frontmatter(path)
                names = re.findall(r"mcp__cwm-roslyn-navigator__([a-z_]+)", fields["tools"])
                self.assertTrue(set(names) <= NAVIGATOR_TOOLS, set(names) - NAVIGATOR_TOOLS)

    def test_db_agents_list_both_mcp_spellings(self):
        for path in self.agents:
            fields, _ = frontmatter(path)
            for server in ("postgres-mcp", "mssql-mcp"):
                bare = re.findall(r"(?<![\w-])mcp__%s__([a-z_]+)" % server, fields["tools"])
                prefixed = re.findall(r"mcp__plugin_agentic-sdd-flow_%s__([a-z_]+)" % server, fields["tools"])
                with self.subTest(agent=os.path.basename(path), server=server):
                    self.assertEqual(set(bare), set(prefixed))


class HandOffs(unittest.TestCase):
    def readme_keys(self):
        readme = read(os.path.join(ROOT, "README.md"))
        section = readme.split("## Company overlay", 1)[1].split("## Roslyn", 1)[0]
        return set(re.findall(r"^\| `([a-z-]+)` \|", section, re.MULTILINE))

    def test_readme_lists_the_keys_agents_use(self):
        keys = self.readme_keys()
        self.assertGreaterEqual(len(keys), 8)
        used = set()
        for path in markdown_files("agents"):
            used |= {key for key in keys if "`%s`" % key in read(path)}
        self.assertEqual(used, keys, "README keys nobody hands off to: %s" % (keys - used))

    def test_example_overlay_maps_known_keys_only(self):
        example = os.path.join(ROOT, "examples", "overlay", ".claude", "agentic-sdd-flow.json")
        cfg = json.loads(read(example))
        handoffs = cfg["extensions"]["handoffs"]
        self.assertNotIn("handoffs", cfg)
        self.assertTrue(handoffs and set(handoffs) <= self.readme_keys(), set(handoffs))
        overlay = os.path.join(ROOT, "examples", "overlay", cfg.get("overlayContract", ".claude/rules/OVERLAY-CONTRACT.md"))
        self.assertTrue(os.path.isfile(overlay), overlay)


class Skills(unittest.TestCase):
    def test_every_skill_has_a_named_skill_md(self):
        dirs = sorted(d for p in PLUGINS for d in glob.glob(os.path.join(p, "skills", "*")) if os.path.isdir(d))
        self.assertGreaterEqual(len(dirs), 50)
        for directory in dirs:
            with self.subTest(skill=os.path.basename(directory)):
                path = os.path.join(directory, "SKILL.md")
                self.assertTrue(os.path.isfile(path), "missing SKILL.md")
                fields, _ = frontmatter(path)
                self.assertIsNotNone(fields)
                self.assertEqual(fields.get("name"), os.path.basename(directory))
                self.assertTrue(fields.get("description"))

    def test_entry_point_skills_are_present(self):
        for plugin, name in ((DOTNET, "dotnet-feature"), (DOTNET, "dotnet-code-review"), (DOTNET, "tests-writer"),
                             (CORE, "architecture-design"), (CORE, "spec-coding"), (CORE, "feature"), (CORE, "html-docs")):
            self.assertTrue(os.path.isfile(os.path.join(plugin, "skills", name, "SKILL.md")), name)

    def test_entry_skill_passes_extensions_and_offers_them(self):
        text = read(os.path.join(DOTNET, "skills", "dotnet-feature", "SKILL.md"))
        calls = re.findall(r"Workflow\(\{ name: 'asf-dotnet:dotnet-sdd', args: \{[^}]*\} \}\)", text)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("...workflowArgs" in call for call in calls), calls)
        self.assertIn("`extensions` = `{ extraReviewers }`", text)
        for point in ("`texts`", "`testing`", "`finalReview`", "`onDone`", "`handoffs`"):
            self.assertIn(point, text)

    def test_core_entry_skill_hands_over_to_the_pack(self):
        text = read(os.path.join(CORE, "skills", "feature", "SKILL.md"))
        self.assertIn("bin/resolve.py", text)
        self.assertIn("entrySkill", text)
        self.assertTrue(os.access(os.path.join(CORE, "bin", "resolve.py"), os.X_OK))


class Delegation(unittest.TestCase):
    """The contract names every specialist a top-level session must hand a whole job to."""

    WORKFLOW_INTERNAL = {"design-simplicity", "design-scalability", "design-boundaries", "design-judge"}
    # Core fallbacks for a workflow role; a pack's contract names its own agent for the job.
    ROLE_FALLBACKS = {"implementer"}

    def section(self):
        text = read(os.path.join(_paths.DOTNET_RULES, "RULES-CONTRACT.md"))
        self.assertIn("## Delegation", text)
        return text.split("## Delegation", 1)[1]

    def test_every_dispatchable_agent_is_in_the_table(self):
        section = self.section()
        agents = {os.path.basename(p)[:-3] for p in markdown_files("agents")} - self.WORKFLOW_INTERNAL - self.ROLE_FALLBACKS
        missing = {a for a in agents if "`%s`" % a not in section}
        self.assertEqual(missing, set())

    def test_table_names_only_existing_agents(self):
        agents = {os.path.basename(p)[:-3] for p in markdown_files("agents")}
        named = set(re.findall(r"^\|[^|]+\| `([a-z-]+)`", self.section(), re.MULTILINE))
        self.assertTrue(named <= agents, named - agents)

    def test_overlapping_skills_point_at_their_agent(self):
        for skill, agent in (("build-fix", "asf-dotnet:build-error-resolver"),
                             ("optimizing-ef-core-queries", "asf-dotnet:ef-core-specialist"),
                             ("postgres-migration", "agentic-sdd-flow:migration-reviewer")):
            fields, _ = frontmatter(plugin_path("skills", skill, "SKILL.md"))
            with self.subTest(skill=skill):
                self.assertIn(agent, fields["description"])


class Rules(unittest.TestCase):
    def test_contract_names_only_existing_rule_files(self):
        contract = read(os.path.join(_paths.DOTNET_RULES, "RULES-CONTRACT.md"))
        for target in LINK.findall(contract):
            self.assertTrue(os.path.isfile(os.path.join(_paths.DOTNET_RULES, target)), target)

    def test_the_split_contracts_keep_every_0_2_12_line_once(self):
        old = read(os.path.join(os.path.dirname(__file__), "fixtures", "rules-contract-0.2.12.md"))
        new = read(os.path.join(_paths.CORE_RULES, "CORE-CONTRACT.md")) + "\n" + read(os.path.join(_paths.DOTNET_RULES, "RULES-CONTRACT.md"))
        rewritten = {
            "(`subagent_type: agentic-sdd-flow:<name>`). Loading the matching skill and doing the work in the",
            "- Delegation follows the **Delegation** section below: whole jobs go to the specialist agents, not to a skill loaded inline.",
        }
        new_lines = [line for line in new.splitlines() if line.strip()]
        for line in old.splitlines():
            if not line.strip() or line in rewritten:
                continue
            with self.subTest(line=line):
                self.assertEqual(new_lines.count(line), 1)

    def test_relative_links_resolve(self):
        broken = []
        for path in markdown_files("rules", "knowledge", "agents") + [os.path.join(ROOT, "README.md")]:
            for target in LINK.findall(read(path)):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                resolved = os.path.normpath(os.path.join(os.path.dirname(path), target.split("#", 1)[0]))
                if not os.path.exists(resolved):
                    broken.append("%s -> %s" % (os.path.relpath(path, ROOT), target))
        self.assertEqual(broken, [])

    def test_readme_check_ids_match_the_gate(self):
        source = read(os.path.join(_paths.DOTNET_SCRIPTS, "check-rules.py"))
        in_code = set(re.findall(r'\(\s*"([a-z0-9-]+)",\s*re\.compile', source))
        in_code |= set(re.findall(r'(?:blocking|advisory)\.append\(\("([a-z0-9-]+)"', source))
        readme = read(os.path.join(ROOT, "README.md"))
        paragraph = readme.split("Check ids you can tune per repository:", 1)[1].split("\n\n", 1)[0]
        in_readme = set(re.findall(r"`([a-z0-9-]+)`", paragraph))
        self.assertEqual(in_readme, in_code)


class Sketches(unittest.TestCase):
    """Design artifacts are drawn as Mermaid: the convention file exists and every design stage is wired to it."""

    REFERENCE = os.path.join(CORE, "skills", "architecture-design", "references", "sketch-conventions.md")

    def test_reference_exists_and_forbids_experimental_c4(self):
        text = read(self.REFERENCE)
        self.assertIn("```mermaid", text)
        self.assertIn("C4Context", text)
        for kind in ("flowchart", "sequenceDiagram", "erDiagram", "stateDiagram-v2"):
            self.assertIn(kind, text)

    def test_design_stages_reference_the_convention(self):
        wired = [os.path.join(CORE, "agents", "design-%s.md" % lens) for lens in ("simplicity", "scalability", "boundaries", "judge")]
        wired += [os.path.join(CORE, "workflows", "architecture-design.js"),
                  os.path.join(CORE, "skills", "architecture-design", "SKILL.md")]
        for path in wired:
            with self.subTest(file=os.path.relpath(path, ROOT)):
                self.assertIn("sketch-conventions.md", read(path))

    def test_workflow_asks_for_mermaid_at_context_proposal_and_spec(self):
        text = read(os.path.join(CORE, "workflows", "architecture-design.js"))
        self.assertGreaterEqual(text.count("sketch-conventions.md"), 4)
        self.assertIn("mermaid fences", text)


class WorkDistribution(unittest.TestCase):
    """Which agent each workflow phase dispatches to — the plugin's division of labour, pinned."""

    EXPECTED = {
        "sdd.js": {
            "Analyze": set(), "Plan review": {"planReviewer"}, "Implement": {"implementer"}, "Reconcile": {"reconciler"},
            "Tests": {"tests"}, "Debug": {"debugger"}, "Review": {"reviewer"}, "Verify": {"verifier"}, "Fix": {"implementer"},
            "Integrate": set(), "Quality gates": set(), "Gap tests": {"gapTests"}, "Final review": {"reviewer"},
        },
        "architecture-design.js": {
            "Drivers": set(), "Context": set(), "Proposals": {"simplicity", "scalability", "boundaries"},
            "Judge": {"judge"}, "Threats": {"security"}, "Data": {"migration"}, "Design review": {"reviewer"},
            "Record": set(), "Spec review": {"reviewer"},
        },
    }
    PARALLEL = {"sdd.js": {"Verify", "Reconcile"}, "architecture-design.js": {"Context", "Proposals", "Judge"}}

    @staticmethod
    def segments(text):
        """Maps each phase label to the AGENT keys dispatched inside that phase's code."""
        found = {}
        parts = re.split(r"phase\('([^']+)'\)", text)
        for label, body in zip(parts[1::2], parts[2::2]):
            found.setdefault(label, {"agents": set(), "parallel": False})
            found[label]["agents"] |= set(re.findall(r"agentType: AGENT\.(\w+)", body))
            if re.search(r"\breview\(", body):
                found[label]["agents"].add("reviewer")
            found[label]["parallel"] |= "parallel(" in body
        return found

    def test_each_phase_goes_to_its_agent(self):
        for name, expected in self.EXPECTED.items():
            found = self.segments(read(os.path.join(CORE, "workflows", name)))
            with self.subTest(workflow=name):
                self.assertEqual(set(found), set(expected), "phases declared vs expected")
                for label, agents in expected.items():
                    self.assertEqual(found[label]["agents"], agents, "%s › %s" % (name, label))

    def test_fan_out_phases_run_in_parallel(self):
        for name, phases in self.PARALLEL.items():
            found = self.segments(read(os.path.join(CORE, "workflows", name)))
            for label in phases:
                with self.subTest(workflow=name, phase=label):
                    self.assertTrue(found[label]["parallel"])

    def test_reviewer_never_implements_and_implementer_never_reviews(self):
        text = read(os.path.join(CORE, "workflows", "sdd.js"))
        found = self.segments(text)
        self.assertNotIn("reviewer", found["Implement"]["agents"] | found["Fix"]["agents"])
        self.assertNotIn("implementer", found["Review"]["agents"] | found["Final review"]["agents"])
        self.assertIn("agentType: AGENT.verifier", text)

    def test_every_stage_has_its_own_reviewer(self):
        sdd = self.segments(read(os.path.join(CORE, "workflows", "sdd.js")))
        design = self.segments(read(os.path.join(CORE, "workflows", "architecture-design.js")))
        self.assertEqual(sdd["Plan review"]["agents"], {"planReviewer"})
        self.assertEqual(design["Design review"]["agents"], {"reviewer"})
        self.assertEqual(design["Spec review"]["agents"], {"reviewer"})
        for path, agent in (("plan-reviewer.md", "plan-reviewer"), ("design-reviewer.md", "design-reviewer")):
            fields, _ = frontmatter(os.path.join(CORE, "agents", path))
            tools = {t.strip() for t in fields["tools"].split(",")}
            self.assertFalse(tools & {"Write", "Edit", "MultiEdit"}, "%s must be read-only" % agent)

    def test_debugger_diagnoses_but_never_fixes(self):
        text = read(os.path.join(CORE, "workflows", "sdd.js"))
        found = self.segments(text)
        self.assertEqual(found["Debug"]["agents"], {"debugger"})
        self.assertNotIn("debugger", found["Fix"]["agents"] | found["Implement"]["agents"])
        fields, _ = frontmatter(os.path.join(CORE, "agents", "debugger.md"))
        self.assertNotIn("Edit", {t.strip() for t in fields["tools"].split(",")})

    def test_meta_phases_match_the_dispatched_phases(self):
        for name in self.EXPECTED:
            text = read(os.path.join(CORE, "workflows", name))
            meta = text.split("\n}\n", 1)[0]
            declared = re.findall(r"title: '([^']+)'", meta)
            with self.subTest(workflow=name):
                self.assertEqual(set(declared), set(self.EXPECTED[name]))


class Tiers(unittest.TestCase):
    """0.2.8: the flow is sized before it runs, and the cheap route is a real route, not a promise."""

    def sdd(self):
        """The .NET alias: the core workflow with the pack's roles and wording baked in."""
        return read(os.path.join(DOTNET, "workflows", "dotnet-sdd.js"))

    def feature(self):
        return read(os.path.join(DOTNET, "skills", "dotnet-feature", "SKILL.md"))

    def test_entry_skill_routes_by_tier(self):
        text = self.feature()
        for tier in ("quick", "light", "standard", "deep"):
            self.assertIn("`%s`" % tier, text, "the entry skill must name the %s tier" % tier)
        self.assertTrue(os.path.isfile(os.path.join(DOTNET, "skills", "dotnet-feature", "references", "sizing.md")))
        self.assertIn("mode: 'light'", text, "the light tier must reach the workflow as an argument")
        self.assertIn("skipPlanReview: true", text, "the standard tier must not pay for the same plan review twice")
        self.assertIn("scope: 'compact'", text, "the design pipeline must be sized too")

    def test_sizing_reference_decides_from_the_brief(self):
        text = read(os.path.join(CORE, "skills", "feature", "references", "sizing.md"))
        for signal in ("Blast radius", "Surface", "Data", "Reach", "Specification"):
            self.assertIn(signal, text)
        self.assertIn("One tier up, never two", text)

    def test_workflow_takes_a_mode_and_light_skips_the_per_task_gate(self):
        text = self.sdd()
        self.assertIn("mode = 'standard'", text)
        self.assertIn("const light = String(mode).toLowerCase() === 'light'", text)
        self.assertIn("workflowArgs.skipPlanReview === true || light", text, "light mode must not run the plan review")
        self.assertIn("if (light || t.kind !== 'code')", text, "light mode must skip the per-task review loop")

    def test_shas_ride_on_the_reports_instead_of_their_own_agents(self):
        text = self.sdd()
        self.assertLessEqual(text.count("await sha("), 4, "a git rev-parse per task per round was 35 % of the workflow's tokens; the survivors are fallbacks only")
        self.assertIn("report.headSha", text)
        self.assertIn("tests.headSha", text)
        self.assertIn("baseSha: { type: 'string' }", text, "the analyze agent already runs Bash: it returns the base SHA")

    def test_test_only_tasks_skip_the_implementer(self):
        text = self.sdd()
        self.assertIn("kind: { enum: ['code', 'tests', 'verify'] }", text)
        self.assertIn("if (t.kind === 'code') {", text)

    def test_a_defect_cannot_be_hidden_behind_a_low_severity(self):
        text = self.sdd()
        self.assertIn("kind: { enum: ['defect', 'convention', 'style'] }", text)
        self.assertIn("f.severity !== 'minor' || f.kind === 'defect'", text, "minor defects must still reach the verifier")
        self.assertIn("severityAdjustment", text)
        review = read(os.path.join(DOTNET, "skills", "dotnet-code-review", "SKILL.md"))
        self.assertIn("Severity floor for defects", review)
        self.assertIn("never below `important`", review)
        verifier = read(os.path.join(CORE, "agents", "findings-verifier.md"))
        self.assertIn("severityAdjustment", verifier)

    def test_minor_defects_are_fixed_in_the_final_wave(self):
        text = self.sdd()
        self.assertIn("const finalMinorDefects", text)
        self.assertIn("const wave = [...blocking, ...finalMinorDefects]", text,
                      "a minor defect must ride with the final fix wave instead of being deferred for ever")

    def test_implementer_and_tests_writer_stay_on_the_branch_and_report_head(self):
        implementer = read(os.path.join(DOTNET, "agents", "dotnet-implementer.md"))
        self.assertIn("Commit on the branch that is already checked out", implementer)
        tests_writer = read(os.path.join(DOTNET, "agents", "tests-writer.md"))
        self.assertIn("git rev-parse HEAD", tests_writer)
        self.assertIn("Cut the padding", tests_writer)

    def test_the_task_agents_work_test_first(self):
        core = read(os.path.join(CORE, "agents", "implementer.md"))
        dotnet = read(os.path.join(DOTNET, "agents", "dotnet-implementer.md"))
        for text in (core, dotnet):
            self.assertIn("test green before change", text)
            self.assertIn('"red": {', text)
            self.assertIn('"green": {', text)
            self.assertIn('"acIds"', text)
            self.assertIn("Commit on the branch that is already checked out", text)
            self.assertIn("contradictions", text)
            self.assertNotIn("Do not write tests", text)
        self.assertEqual(re.findall(r"dotnet|roslyn|nuget|csproj|xunit", core, re.IGNORECASE), [])
        self.assertIn("roslyn-query.py", dotnet)

    def test_agents_share_one_context_pack_instead_of_re_deriving(self):
        text = self.sdd()
        self.assertIn("context-pack.md", text, "the Analyze phase writes the pack once")
        self.assertIn("contextPack: { type: 'string' }", text)
        self.assertIn("const PACK = (", text)
        self.assertGreaterEqual(text.count("${PACK("), 5, "every dispatched agent must be handed the pack")
        self.assertIn("get_nuget_packages", text, "the pack settles the convention-deciding packages once")
        self.assertIn("read it instead of reconstructing the change from the diff", text,
                      "tests-writer gets the implementer's report rather than re-deriving intent")
        self.assertIn("Do not read the full dotnet-code-review SKILL.md", text,
                      "a scoped re-review must not re-read the 326-line skill and the checklist")

    def test_the_run_has_a_journal_and_tasks_inherit_their_dependencies(self):
        text = self.sdd()
        self.assertIn("journal.md", text, "the append-only scratchpad the next agent reads")
        self.assertIn(">> ${JOURNAL}", text, "every agent appends exactly one line")
        self.assertIn("const inheritedOf = (t) => (t.dependsOn || [])", text, "dependsOn selects the reports a task inherits")
        self.assertIn("read their reports before you start rather than reading their code", text)

    def test_review_mode_gates_a_branch_written_elsewhere(self):
        text = self.sdd()
        self.assertIn("const reviewOnly = String(mode).toLowerCase() === 'review'", text)
        self.assertIn("if (!skipPlanReview && !reviewOnly)", text, "review mode has no plan to review")
        self.assertIn("  if (finalVerdict) {\n    // Final findings go through the verifier", text, "every final review goes through the verifier")
        feature = self.feature()
        self.assertIn("mode: 'review'", feature, "the mix route reaches the workflow as review mode")
        self.assertIn("`mix`", feature)

    def test_the_gate_proposes_routes_with_measured_costs(self):
        feature = self.feature()
        sizing = read(os.path.join(DOTNET, "skills", "dotnet-feature", "references", "sizing.md"))
        for route in ("superpowers", "mix", "agentic"):
            self.assertIn(route, feature.lower())
        self.assertIn("Recommend", feature)
        self.assertIn("measured", sizing.lower())
        self.assertIn("$2.23", sizing, "the estimates shown to the user must be the measured ones")

    def test_a_contradiction_is_reconciled_not_guessed(self):
        text = self.sdd()
        self.assertIn("contradictions: { type: 'array'", text, "the implementer reports a brief-vs-repository contradiction instead of picking a side")
        self.assertIn("verdict: { enum: ['brief', 'code', 'undecided'] }", text)
        self.assertIn("status: 'contradiction'", text, "a code/undecided verdict returns the evidence to the caller")
        self.assertIn("truth[t.id]", text, "the caller's ruling reruns the task")
        agent = read(os.path.join(CORE, "agents", "evidence-reconciler.md"))
        for tier in ("executed", "decided", "descriptive", "intent"):
            self.assertIn(tier, agent)
        self.assertIn("never", agent.lower())
        implementer = read(os.path.join(DOTNET, "agents", "dotnet-implementer.md"))
        self.assertIn("contradictions", implementer)
        docs_sync = read(os.path.join(CORE, "agents", "docs-sync.md"))
        self.assertIn("evidence-reconciler", docs_sync, "docs-sync must not rewrite a record toward a brief")
        feature = self.feature()
        self.assertIn("evidence-reconciler", feature)
        self.assertIn("status: 'contradiction'", feature)

    def test_design_pipeline_can_run_compact(self):
        text = read(os.path.join(CORE, "workflows", "architecture-design.js"))
        self.assertIn("const compact = String(scope).toLowerCase() === 'compact'", text)
        self.assertIn("const runThreats = !recordOnly && (!compact || trustBoundaryChange)", text)
        self.assertIn("const runData = !recordOnly && (!compact || dataChange)", text)
        self.assertIn("(compact ? 1 : 3)", text, "a compact panel scores once instead of five times")


class Workflows(unittest.TestCase):
    workflows = sorted(glob.glob(os.path.join(CORE, "workflows", "*.js")) + glob.glob(os.path.join(DOTNET, "workflows", "*.js")))

    def test_the_core_workflows_and_the_pack_alias_ship(self):
        self.assertEqual(sorted(names(CORE, "workflows", ".js")), ["architecture-design", "sdd"])
        self.assertEqual(sorted(names(DOTNET, "workflows", ".js")), ["dotnet-sdd"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_scripts_parse(self):
        for path in self.workflows:
            with self.subTest(workflow=os.path.basename(path)):
                proc = subprocess.run(["node", "--check", path], capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_meta_is_a_literal_with_phases(self):
        for path in self.workflows:
            with self.subTest(workflow=os.path.basename(path)):
                text = read(path)
                self.assertTrue(text.startswith("export const meta = {"))
                meta = text.split("\n}\n", 1)[0]
                self.assertIn("name: '%s'," % os.path.basename(path)[:-3], meta)
                self.assertIn("description:", meta)
                self.assertIn("phases:", meta)
                self.assertNotIn("${", meta, "meta must be a pure literal")

    def test_dispatched_agents_exist_and_are_namespaced(self):
        core_agents = names(CORE, "agents", ".md")
        for name in ("sdd.js", "architecture-design.js"):
            path = os.path.join(CORE, "workflows", name)
            with self.subTest(workflow=name):
                text = read(path)
                self.assertIn("const PREFIX = 'agentic-sdd-flow:'", text)
                found = set(re.findall(r"PREFIX \+ '([a-z-]+)'", text))
                self.assertTrue(found)
                self.assertTrue(found <= core_agents, found - core_agents)
                self.assertNotIn("agentType: '", text.replace("agentType: PREFIX", ""),
                                 "agents must be dispatched through PREFIX or a role")
        self.assertIn("const PACK_ROLES = {}", read(os.path.join(CORE, "workflows", "sdd.js")))

    def test_the_pack_alias_bakes_in_existing_pack_agents(self):
        alias = read(os.path.join(DOTNET, "workflows", "dotnet-sdd.js"))
        roles = json.loads(re.search(r"const PACK_ROLES = (\{.*?\n\})", alias, re.DOTALL).group(1))
        dotnet_agents = names(DOTNET, "agents", ".md")
        for role in ("implementer", "reviewer", "tests"):
            plugin, name = roles[role].split(":", 1)
            self.assertEqual(plugin, "asf-dotnet")
            self.assertIn(name, dotnet_agents)


if __name__ == "__main__":
    unittest.main()
