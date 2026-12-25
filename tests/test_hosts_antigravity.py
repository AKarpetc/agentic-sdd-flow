"""Antigravity host: skills.json, rules and subagents generated from the Claude Code sources."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths
from asf_hosts import antigravity as agy
from asf_hosts import cli

SKILL = "---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\nBody.\n"
AGENT = ("---\nname: {name}\ndescription: Reviews a diff.\n  Read-only.\nmodel: opus\n"
         "tools: Read, Grep, Glob, Bash, mcp__tracker__gitlab-get-mr, mcp__tracker__gitlab-compare\n---\n\nYou review.\n")


class HostCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "proj"
        (self.root / ".claude").mkdir(parents=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.packs = self.tmp / "plugins"
        self.core = self.packs / "agentic-sdd-flow"
        (self.core / "rules").mkdir(parents=True)
        (self.core / "rules" / "CORE-CONTRACT.md").write_text("# Core Contract\n\nService first.\n", encoding="utf-8")
        dotnet = self.packs / "asf-dotnet" / "rules"
        dotnet.mkdir(parents=True)
        (dotnet.parent / "pack.json").write_text('{"name": "asf-dotnet", "version": "0.5.0"}', encoding="utf-8")
        (dotnet / "RULES-CONTRACT.md").write_text("# Rules Contract\n\nSee [tests](test-convention.md).\n",
                                                  encoding="utf-8")
        (dotnet / "test-convention.md").write_text("# Test Conventions\n\nxUnit.\n", encoding="utf-8")

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def config(self, hosts: dict, **extra) -> None:
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"hosts": {"antigravity": hosts}, **extra}))

    def skill(self, name: str, desc: str = "Does a thing.", folder: str | None = None) -> None:
        self.write(f".claude/skills/{folder or name}/SKILL.md", SKILL.format(name=name, desc=desc))

    def plan(self) -> agy.Plan:
        return agy.plan(self.root, core_root=self.core)


class SkillCheckTest(HostCase):
    def test_a_skill_needs_a_name_equal_to_its_folder_and_a_description(self):
        self.skill("good")
        self.skill("other", folder="renamed")
        self.skill("empty", desc="")
        self.write(".claude/skills/bare/SKILL.md", "# No frontmatter\n")
        problems = {p.name: p for p in agy.check_skills(self.root / ".claude" / "skills")}
        self.assertEqual(sorted(problems), ["bare", "empty", "renamed"])
        self.assertIn("frontmatter", problems["bare"].errors[0])
        self.assertIn("name", problems["renamed"].warnings[0])
        self.assertIn("description", problems["empty"].errors[0])

    def test_claude_only_tools_without_a_fallback_are_a_warning(self):
        self.write(".claude/skills/flow/SKILL.md", SKILL.format(name="flow", desc="d") + "Run Workflow({ name: 'sdd' }).\n")
        self.write(".claude/skills/both/SKILL.md", SKILL.format(name="both", desc="d")
                   + "Call mcp__tracker__jira-get-issue.\n\n## Antigravity\n\nUse call_mcp_tool.\n")
        problems = {p.name: p for p in agy.check_skills(self.root / ".claude" / "skills")}
        self.assertEqual(sorted(problems), ["flow"])
        self.assertEqual(problems["flow"].errors, [])
        self.assertIn("Workflow", problems["flow"].warnings[0])


class SkillsManifestTest(HostCase):
    def test_skills_json_points_at_the_claude_skills_and_excludes_claude_only_and_broken_ones(self):
        self.config({"skills": {"exclude": ["local-browser"]}})
        self.skill("good")
        self.skill("local-browser")
        self.skill("empty", desc="")
        out = self.plan().file(".agents/skills.json")
        self.assertEqual(json.loads(out.content),
                         {"entries": [{"path": ".claude/skills", "exclude": ["empty", "local-browser"]}]})

    def test_no_hosts_block_means_no_plan(self):
        self.skill("good")
        self.assertEqual(self.plan().outputs, [])


class RulesTest(HostCase):
    def test_project_rules_become_relative_symlinks(self):
        self.config({})
        self.write(".claude/rules/OVERLAY.md", "---\ntrigger: always_on\n---\n\n# Overlay\n")
        out = self.plan().file(".agents/rules/OVERLAY.md")
        self.assertEqual((out.kind, out.target), ("symlink", "../../.claude/rules/OVERLAY.md"))

    def test_a_rule_without_a_trigger_is_an_error_that_fix_repairs(self):
        self.config({})
        rule = self.write(".claude/rules/OVERLAY.md", "# Overlay\n\nText.\n")
        self.assertIn("trigger", self.plan().errors[0])
        agy.fix_rules(self.root)
        self.assertEqual(rule.read_text(encoding="utf-8"), "---\ntrigger: always_on\n---\n\n# Overlay\n\nText.\n")
        self.assertEqual(self.plan().errors, [])

    def test_fix_adds_the_trigger_to_existing_frontmatter(self):
        self.config({})
        rule = self.write(".claude/rules/R.md", "---\npaths:\n  - \"**/*.cs\"\n---\n\n# R\n")
        agy.fix_rules(self.root)
        self.assertEqual(rule.read_text(encoding="utf-8"),
                         "---\ntrigger: always_on\npaths:\n  - \"**/*.cs\"\n---\n\n# R\n")

    def test_a_rule_over_22_kb_must_be_split(self):
        self.config({})
        self.write(".claude/rules/BIG.md", "---\ntrigger: always_on\n---\n\n" + "x" * 22_100 + "\n")
        self.assertIn("split", self.plan().errors[0])

    def test_pack_rules_are_copied_with_the_contract_always_on_and_full_texts_on_demand(self):
        self.config({"packRules": ["asf-dotnet"]})
        plan = self.plan()
        core = plan.file(".agents/rules/asf-core-contract.md")
        self.assertTrue(core.content.startswith("---\ntrigger: always_on\n---\n"))
        contract = plan.file(".agents/rules/asf-dotnet-rules-contract.md")
        self.assertIn("trigger: always_on", contract.content)
        self.assertIn("[tests](asf-dotnet-test-convention.md)", contract.content)
        full = plan.file(".agents/rules/asf-dotnet-test-convention.md")
        self.assertIn("trigger: model_decision", full.content)
        self.assertIn("description: Test Conventions", full.content)
        self.assertIn("Generated by asf-hosts from asf-dotnet 0.5.0", full.content)


class AgentsTest(HostCase):
    def test_project_agents_become_antigravity_subagents_in_the_named_plugin(self):
        self.config({"agents": {"plugin": "acme-skills"}})
        self.write(".claude/agents/reviewer.md", AGENT.format(name="reviewer"))
        plan = self.plan()
        agent = plan.file("~/.gemini/config/plugins/acme-skills/agents/reviewer.md")
        head = agent.content.split("\n---\n", 1)[0]
        self.assertIn("subagent: true", head)
        self.assertIn("mainAgent: false", head)
        self.assertIn("tools: [read_file, run_command, manage_task, call_mcp_tool]", head)
        self.assertIn("description: Reviews a diff.\n  Read-only.", head)
        self.assertNotIn("model:", head)
        self.assertIn('ServerName: "tracker"', agent.content)
        self.assertIn("`gitlab-get-mr`", agent.content)
        self.assertTrue(agent.content.endswith("You review.\n"))
        manifest = json.loads(plan.file("~/.gemini/config/plugins/acme-skills/plugin.json").content)
        self.assertEqual(manifest["name"], "acme-skills")


class DescriptionTest(unittest.TestCase):
    def test_a_long_subagent_description_is_cut_at_a_sentence_for_antigravitys_budget(self):
        long = "First sentence says what it does. " + "Second sentence adds detail. " * 30
        text = "---\nname: a\ndescription: " + long + "\ntools: Read\n---\n\nBody.\n"
        _, converted = agy.convert_agent(text)
        head = converted.split("\n---\n", 1)[0]
        desc = json.loads(head.split("description: ", 1)[1].split("\nsubagent:", 1)[0])
        self.assertLessEqual(len(desc), agy.DESCRIPTION_LIMIT)
        self.assertTrue(desc.startswith("First sentence says what it does."))
        self.assertTrue(desc.endswith("."))


class ApplyTest(HostCase):
    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = cli.main([*argv, "--project-dir", str(self.root), "--core-root", str(self.core)])
        return code, out.getvalue()

    def test_the_named_folder_wins_over_the_project_of_the_session(self):
        self.config({"packRules": ["asf-dotnet"]})
        session = self.root / "session"
        session.mkdir()
        with patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(session)}):
            self.assertNotIn("not configured", self.run_cli("sync")[1])
        self.assertEqual(list(session.iterdir()), [])

    def test_sync_writes_everything_and_check_then_reports_no_drift(self):
        self.config({"packRules": ["asf-dotnet"], "agents": {"plugin": "p"}})
        self.skill("good")
        self.write(".claude/rules/O.md", "---\ntrigger: always_on\n---\n\n# O\n")
        self.write(".claude/agents/a.md", AGENT.format(name="a"))
        self.assertEqual(self.run_cli("check")[0], 1)
        self.assertEqual(self.run_cli("sync")[0], 0)
        self.assertTrue((self.root / ".agents" / "rules" / "O.md").is_symlink())
        self.assertEqual((self.root / ".agents" / "rules" / "O.md").read_text(encoding="utf-8"),
                         "---\ntrigger: always_on\n---\n\n# O\n")
        self.assertTrue((self.home / ".gemini/config/plugins/p/agents/a.md").is_file())
        self.assertEqual(self.run_cli("check"), (0, "antigravity: in sync\n"))

    def test_sync_removes_outputs_it_generated_before_but_never_foreign_files(self):
        self.config({})
        self.write(".claude/rules/O.md", "---\ntrigger: always_on\n---\n\n# O\n")
        self.write(".agents/rules/mine.md", "---\ntrigger: always_on\n---\n\nhand written\n")
        self.run_cli("sync")
        (self.root / ".claude" / "rules" / "O.md").unlink()
        self.run_cli("sync")
        self.assertFalse((self.root / ".agents" / "rules" / "O.md").exists())
        self.assertTrue((self.root / ".agents" / "rules" / "mine.md").exists())

    def test_sync_refuses_to_replace_a_foreign_file_with_different_content(self):
        self.config({})
        self.write(".claude/rules/O.md", "---\ntrigger: always_on\n---\n\n# O\n")
        self.write(".agents/rules/O.md", "an old copy\n")
        code, out = self.run_cli("sync")
        self.assertEqual(code, 1)
        self.assertIn(".agents/rules/O.md", out)
        self.assertEqual((self.root / ".agents" / "rules" / "O.md").read_text(encoding="utf-8"), "an old copy\n")

    def test_sync_with_errors_writes_nothing(self):
        self.config({})
        self.write(".claude/rules/O.md", "# no trigger\n")
        code, out = self.run_cli("sync")
        self.assertEqual(code, 1)
        self.assertIn("trigger", out)
        self.assertFalse((self.root / ".agents").exists())


if __name__ == "__main__":
    unittest.main()


class GlobalTest(HostCase):
    def plugin(self, name: str) -> Path:
        root = self.packs / name
        (root / "skills").mkdir(parents=True, exist_ok=True)
        (root / "agents").mkdir(parents=True, exist_ok=True)
        return root

    def select(self, skills: list[str], agents: list[str]) -> None:
        path = self.home / ".agentic-sdd-flow" / "antigravity.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"skills": skills, "agents": agents}), encoding="utf-8")

    def test_only_the_selected_plugin_skills_and_subagents_are_shown(self):
        core = self.plugin("agentic-sdd-flow")
        for name in ("docker", "feature", "spare"):
            (core / "skills" / name).mkdir()
            (core / "skills" / name / "SKILL.md").write_text(SKILL.format(name=name, desc="d"), encoding="utf-8")
        for name in ("docs-sync", "debugger"):
            (core / "agents" / f"{name}.md").write_text(AGENT.format(name=name), encoding="utf-8")
        self.select(["docker", "feature", "gone"], ["docs-sync"])
        plan = agy.plan_global(self.core)
        skills = json.loads(plan.file("~/.gemini/config/skills.json").content)
        self.assertEqual(skills, {"entries": [{"path": str(core / "skills"), "include_only": ["docker", "feature"]}]})
        agent = plan.file("~/.gemini/config/plugins/agentic-sdd-flow/agents/docs-sync.md")
        self.assertIn("subagent: true", agent.content)
        self.assertNotIn("debugger", " ".join(o.shown for o in plan.outputs))
        self.assertIn("'gone'", " ".join(plan.warnings))

    def test_antigravity_sessions_get_the_hub_and_memory_server(self):
        self.plugin("agentic-sdd-flow")
        self.select([], [])
        plan = agy.plan_global(self.core)
        config = json.loads(plan.file("~/.gemini/config/plugins/agentic-sdd-flow/mcp_config.json").content)
        server = config["mcpServers"]["asf-hub"]
        self.assertEqual(server["command"], "python3")
        self.assertEqual(server["args"][-1], "mcp")
        self.assertTrue(server["args"][0].endswith("/scripts/asf-hub.py"))
        self.assertEqual(server["env"], {"ASF_HUB_TOOL": "antigravity"})
        self.assertIsNotNone(plan.file("~/.gemini/config/plugins/agentic-sdd-flow/plugin.json"))

    def test_personal_skills_and_rules_are_shown_without_copies(self):
        self.plugin("agentic-sdd-flow")
        personal = self.home / ".claude" / "skills" / "qr-code"
        personal.mkdir(parents=True)
        (personal / "SKILL.md").write_text(SKILL.format(name="qr-code", desc="d"), encoding="utf-8")
        rules = self.home / ".claude" / "rules"
        rules.mkdir()
        (rules / "common.md").write_text("---\ntrigger: always_on\n---\n\n# Common\n", encoding="utf-8")
        path = self.home / ".agentic-sdd-flow" / "antigravity.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"skills": [], "agents": [], "userSkills": ["qr-code"]}), encoding="utf-8")
        plan = agy.plan_global(self.core)
        skills = json.loads(plan.file("~/.gemini/config/skills.json").content)
        self.assertIn({"path": "~/.claude/skills", "include_only": ["qr-code"]}, skills["entries"])
        rule = plan.file("~/.gemini/config/plugins/agentic-sdd-flow/rules/common.md")
        self.assertEqual((rule.kind, rule.target), ("symlink", "../../../../../.claude/rules/common.md"))
        plan.file("~/.gemini/config/plugins/agentic-sdd-flow/plugin.json")

    def test_a_name_that_differs_from_the_folder_warns_but_keeps_the_skill(self):
        core = self.plugin("agentic-sdd-flow")
        (core / "skills" / "folder").mkdir()
        (core / "skills" / "folder" / "SKILL.md").write_text(SKILL.format(name="other", desc="d"), encoding="utf-8")
        [problem] = agy.check_skills(core / "skills")
        self.assertEqual(problem.errors, [])
        self.assertIn("folder name", problem.warnings[0])

    def test_a_skill_heading_named_workflow_is_not_claude_only(self):
        core = self.plugin("agentic-sdd-flow")
        (core / "skills" / "ef").mkdir()
        (core / "skills" / "ef" / "SKILL.md").write_text(SKILL.format(name="ef", desc="d") + "## Workflow\n\n1. Read.\n",
                                                         encoding="utf-8")
        self.assertEqual(agy.check_skills(core / "skills"), [])

    def test_without_a_selection_nothing_global_is_planned(self):
        self.plugin("agentic-sdd-flow")
        self.assertIsNone(agy.plan_global(self.core).manifest)

    def test_global_sync_records_its_outputs_beside_the_antigravity_config(self):
        core = self.plugin("agentic-sdd-flow")
        (core / "agents" / "docs-sync.md").write_text(AGENT.format(name="docs-sync"), encoding="utf-8")
        self.select([], ["docs-sync"])
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = cli.main(["sync", "--global", "--core-root", str(self.core)])
        self.assertEqual(code, 0, out.getvalue())
        self.assertTrue((self.home / ".gemini" / "config" / ".asf-hosts.json").is_file())


class HookTest(HostCase):
    def hook(self, file_path: Path) -> str:
        script = os.path.join(_paths.CORE_SCRIPTS, "hosts-sync-hook.py")
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        env["ASF_HOSTS_CORE_ROOT"] = str(self.core)
        payload = {"hook_event_name": "PostToolUse", "cwd": str(self.root),
                   "tool_input": {"file_path": str(file_path)}}
        import subprocess
        import sys
        proc = subprocess.run([sys.executable, script], input=json.dumps(payload), capture_output=True,
                              text=True, env=env, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_editing_a_rule_resyncs_the_antigravity_copy(self):
        self.config({})
        rule = self.write(".claude/rules/O.md", "---\ntrigger: always_on\n---\n\n# O\n")
        self.assertEqual(self.hook(rule), "")
        self.assertTrue((self.root / ".agents" / "rules" / "O.md").is_symlink())

    def test_a_broken_skill_is_reported_back_to_the_agent(self):
        self.config({})
        skill = self.write(".claude/skills/new-one/SKILL.md", "# forgot the frontmatter\n")
        out = json.loads(self.hook(skill))
        context = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("new-one", context)
        self.assertIn("frontmatter", context)

    def test_files_outside_the_sources_are_ignored(self):
        self.config({})
        other = self.write("src/app.py", "x = 1\n")
        self.assertEqual(self.hook(other), "")
        self.assertFalse((self.root / ".agents").exists())
