"""The orchestrate skill, its brief template and the session hub docs match the asf-hub CLI they describe."""
from __future__ import annotations

import os
import re
import unittest

import _paths
from asf_hub import cli, mcp

import asf_config

SKILL_DIR = os.path.join(_paths.CORE_ROOT, "skills", "orchestrate")
SKILL = os.path.join(SKILL_DIR, "SKILL.md")
TEMPLATE = os.path.join(SKILL_DIR, "brief-template.md")
DOCS = (os.path.join(_paths.REPO_ROOT, "docs", "orchestrate.md"),
        os.path.join(_paths.REPO_ROOT, "docs", "orchestrate.ru.md"))
README = os.path.join(_paths.REPO_ROOT, "README.md")
BRIEF_SECTIONS = ("Task and acceptance criteria", "Context from the code", "Decisions", "Constraints", "Done when",
                  "Memory", "Rules")
BYPASS = ("--dangerously-skip-permissions", "bypassPermissions")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def subcommands() -> set[str]:
    parser = cli.build_parser()
    action = next(a for a in parser._actions if a.dest == "action")
    return set(action.choices)


def commands_used(text: str) -> set[str]:
    return set(re.findall(r"asf-hub ([a-z]+)", text))


class OrchestrateSkill(unittest.TestCase):
    def test_skill_names_every_cli_command_it_uses_and_they_exist(self):
        used = commands_used(read(SKILL))
        self.assertTrue({"join", "dispatch", "wait", "team", "tell"} <= used, used)
        self.assertEqual(used - subcommands(), set())

    def test_skill_runs_the_config_check_waits_in_the_background_and_names_the_reviewers(self):
        text = read(SKILL)
        for phrase in ("resolve.py", "--check", "--dry-run", "run_in_background", "brief-template.md",
                       "asf-python:py-reviewer", "asf-typescript:ts-reviewer", "asf-swift:swift-reviewer",
                       "/asf-dotnet:dotnet-code-review", "What to remember", "docs/orchestrate.md"):
            self.assertIn(phrase, text)

    def test_skill_stays_short(self):
        self.assertLessEqual(len(read(SKILL).splitlines()), 200)

    def test_brief_template_has_required_sections(self):
        headings = re.findall(r"^#{2,3} (.+?)\s*$", read(TEMPLATE), re.MULTILINE)
        for section in BRIEF_SECTIONS:
            self.assertIn(section, headings)

    def test_brief_template_rules_name_the_contracts_per_tool(self):
        rules = read(TEMPLATE).split("## Rules", 1)[1]
        for phrase in ("Antigravity", "CORE-CONTRACT.md", "rules contract", "overlay", "Claude"):
            self.assertIn(phrase, rules)

    def test_skill_fills_the_brief_memory_from_recall(self):
        text = read(SKILL)
        self.assertIn("asf-hub memory recall --repo", text)
        self.assertIn("memory_propose", text)

    def test_skill_explains_relay_events_and_stops(self):
        text = read(SKILL)
        self.assertIn("relay", text)
        self.assertIn("relay stopped", text)

    def test_skill_says_agy_off_path_is_still_found(self):
        self.assertIn("~/.gemini/bin/agy", read(SKILL))

    def test_skill_forbids_bypass_flags(self):
        text = read(SKILL)
        for flag in BYPASS:
            self.assertIn(flag, text)
        for path in (SKILL, TEMPLATE) + DOCS:
            for line in read(path).splitlines():
                if any(flag in line for flag in BYPASS):
                    with self.subTest(path=os.path.basename(path), line=line):
                        self.assertRegex(line.lower(), r"never|никогда|refuse|отказ")


class HubDocs(unittest.TestCase):
    def test_docs_cover_every_command_tool_and_config_key(self):
        keys = set(asf_config.ORCHESTRATION_DEFAULTS) | {"command", "model"}
        tools = {t["name"] for t in mcp.TOOLS}
        for path in DOCS:
            text = read(path)
            with self.subTest(doc=os.path.basename(path)):
                self.assertEqual(subcommands() - commands_used(text), set())
                self.assertEqual({t for t in tools if t not in text}, set())
                self.assertEqual({k for k in keys if not re.search(rf"[`.]{k}\b", text)}, set())
                for fact in ("ASF_HUB_DIR", "~/.agentic-sdd-flow/hub", "hub.db", "bin/asf-hub", "127.0.0.1",
                             "temp/plans/orchestrate", "feature/{key}", "ASF_HUB_SESSION"):
                    self.assertIn(fact, text)

    def test_docs_are_paired_and_linked_from_the_readme(self):
        en, ru = (read(p) for p in DOCS)
        self.assertIn("orchestrate.ru.md", en)
        self.assertIn("(orchestrate.md)", ru)
        readme = read(README)
        self.assertIn("docs/orchestrate.md", readme)
        self.assertIn("## Session hub and orchestrator", readme)
        self.assertIn("asf-hub", readme.split("\n", 8)[6])

    def test_docs_name_the_worker_default_and_say_auto_mode_does_not_block_push(self):
        en, ru = (read(p) for p in DOCS)
        self.assertIn("`<project>-<key in lower case>-<tool>`", en)
        self.assertIn("`<project>-<key в нижнем регистре>-<tool>`", ru)
        self.assertIn("Auto permission mode does not technically block `git push`", " ".join(en.split()))
        self.assertIn("Режим auto технически не запрещает `git push`", " ".join(ru.split()))
        self.assertIn("Auto mode does not block `git push`", " ".join(read(SKILL).split()))
        for text in (en, ru, read(SKILL)):
            self.assertNotIn("by construction", text)

    def test_readme_lists_asf_hub_among_the_mcp_servers(self):
        section = read(README).split("## MCP servers", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(section, r"\n\| `asf-hub` [^\n]*\| [^\n]*`hub_\*` tools")

    def test_english_and_russian_docs_have_the_same_headings_per_level(self):
        en, ru = (read(p) for p in DOCS)
        for level in ("#", "##", "###"):
            with self.subTest(level=level):
                self.assertEqual(len(re.findall(rf"^{level} ", en, re.M)), len(re.findall(rf"^{level} ", ru, re.M)))


if __name__ == "__main__":
    unittest.main()
