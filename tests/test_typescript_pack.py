"""Structural lint of the asf-typescript pack: manifests, hooks, contract, injection and the workflow alias."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths

ROOT = _paths.REPO_ROOT
TS = _paths.TS_ROOT
DOTNET = _paths.DOTNET_ROOT


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load_json(*parts):
    return json.loads(read(os.path.join(*parts)))


class Manifests(unittest.TestCase):
    def test_plugin_depends_on_the_core_and_declares_the_language_server(self):
        plugin = load_json(TS, ".claude-plugin", "plugin.json")
        self.assertEqual(plugin["name"], "asf-typescript")
        self.assertEqual(plugin["version"], "0.2.4")
        self.assertEqual(plugin["dependencies"], ["agentic-sdd-flow"])
        server = plugin["lspServers"]["typescript"]
        self.assertEqual(server["command"], "typescript-language-server")
        self.assertEqual(server["args"], ["--stdio"])
        mapping = server["extensionToLanguage"]
        self.assertEqual(mapping[".ts"], "typescript")
        self.assertEqual(mapping[".tsx"], "typescriptreact")
        self.assertEqual(mapping[".js"], "javascript")
        self.assertEqual(mapping[".jsx"], "javascriptreact")
        self.assertTrue(all(ext.startswith(".") for ext in mapping))

    def test_marketplace_lists_the_pack_at_its_version(self):
        market = load_json(ROOT, ".claude-plugin", "marketplace.json")
        entry = {p["name"]: p for p in market["plugins"]}["asf-typescript"]
        self.assertEqual(entry["source"], "./plugins/asf-typescript")
        self.assertEqual(entry["version"], "0.2.4")

    def test_pack_carries_every_key_the_dotnet_pack_has(self):
        pack = load_json(TS, "pack.json")
        dotnet = load_json(DOTNET, "pack.json")
        self.assertEqual(set(dotnet) - set(pack), set())
        for key in ("sourceGlobs", "excludeGlobs", "gate", "navigation"):
            self.assertIn(key, pack)
        self.assertEqual(pack["name"], "asf-typescript")
        self.assertEqual(pack["version"], load_json(TS, ".claude-plugin", "plugin.json")["version"])
        self.assertLess(pack["priority"], dotnet["priority"])
        self.assertEqual(pack["gate"]["mode"], "advisory")
        self.assertIn("test", pack["commands"])
        self.assertEqual(set(pack["risk"]), set(dotnet["risk"]))
        self.assertEqual(set(pack["riskKeywords"]), set(dotnet["riskKeywords"]))

    def test_roles_use_the_core_implementer_and_the_pack_reviewer_and_tests_writer(self):
        roles = load_json(TS, "pack.json")["roles"]
        self.assertEqual(roles["implementer"], "agentic-sdd-flow:implementer")
        self.assertEqual(roles["reviewer"], "asf-typescript:ts-reviewer")
        self.assertEqual(roles["gapTests"], "asf-typescript:ts-tests-writer")
        self.assertEqual(roles["tests"], roles["gapTests"])

    def test_globs_need_no_brace_expansion(self):
        pack = load_json(TS, "pack.json")
        globs = pack["sourceGlobs"] + pack["excludeGlobs"] + pack["testGlobs"]
        globs += [g for group in pack["risk"].values() for g in group]
        self.assertEqual([g for g in globs if "{" in g], [], "size.py and trace.py do not expand braces")

    def test_ac_tag_reads_ids_from_test_titles_only(self):
        pattern = re.compile(load_json(TS, "pack.json")["acTag"]["pattern"])
        found = lambda text: [m.group(1) if pattern.groups else m.group(0) for m in pattern.finditer(text)]
        self.assertEqual(found('it("AC-3: returns 409 when the slot is taken", () => {'), ["AC-3"])
        self.assertEqual(found("test('AC-3, AC-12: rejects an expired token', async () => {"), ["AC-3", "AC-12"])
        self.assertEqual(found("  // AC-5 is covered elsewhere"), [])
        self.assertEqual(found("it('returns 200 for AC-7 data', () => {"), [])

    def test_every_plugin_file_the_hooks_name_exists(self):
        hooks = load_json(TS, "hooks", "hooks.json")["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "SubagentStart", "UserPromptSubmit", "PostToolUse", "PreToolUse"})
        self.assertEqual(hooks["PostToolUse"][0]["matcher"], "Write|Edit|MultiEdit")
        self.assertIn("check-lint.py", hooks["PostToolUse"][0]["hooks"][0]["command"])
        for groups in hooks.values():
            for group in groups:
                for hook in group["hooks"]:
                    match = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\"\s]+)", hook["command"])
                    self.assertIsNotNone(match, hook["command"])
                    self.assertTrue(os.path.isfile(os.path.join(TS, match.group(1))), match.group(1))

    def test_the_pack_carries_the_licence_and_notices(self):
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            self.assertEqual(read(os.path.join(TS, name)), read(os.path.join(ROOT, name)), name)


class Contract(unittest.TestCase):
    text = read(os.path.join(TS, "rules", "RULES-CONTRACT.md"))

    def test_contract_carries_no_evidence_comments(self):
        self.assertNotIn("<!--", self.text)
        self.assertNotIn("seen in", self.text)

    def test_contract_names_the_platform_sections_and_the_ac_form(self):
        for heading in ("## Types (TypeScript only)", "## Cloudflare Workers", "## React",
                        "## Atlassian Forge / JavaScript-only", "## Tests", "## Delegation"):
            self.assertIn(heading, self.text)
        self.assertIn('it("AC-3: returns 409 when', self.text)

    def test_delegation_names_the_pack_entry_points(self):
        section = self.text.split("## Delegation", 1)[1]
        for name in ("/asf-typescript:ts-feature", "`ts-reviewer`", "`ts-tests-writer`"):
            self.assertIn(name, section)


class Alias(unittest.TestCase):
    def test_the_alias_workflow_carries_the_pack_roles_and_text(self):
        pack = load_json(TS, "pack.json")
        alias = read(os.path.join(TS, "workflows", "ts-sdd.js"))
        self.assertIn("name: 'ts-sdd',", alias)
        self.assertIn("const PACK_ROLES = " + json.dumps(pack["roles"], indent=2), alias)
        self.assertIn("const PACK_TEXT = " + json.dumps(pack["workflowText"], indent=2, ensure_ascii=False), alias)
        self.assertTrue({"review", "scopedReview", "contextSources", "testRun"} <= set(pack["workflowText"]))

    def test_the_alias_carries_no_dotnet_wording(self):
        pack = load_json(TS, "pack.json")
        text = json.dumps(pack["workflowText"])
        self.assertEqual(re.findall(r"dotnet|roslyn|nuget|csproj|xunit", text, re.IGNORECASE), [])


def frontmatter(path):
    text = read(path)
    if not text.startswith("---\n"):
        return None
    block = text[4:text.find("\n---\n", 4)]
    fields = {}
    for match in re.finditer(r"^([A-Za-z_-]+):[ \t]*(.*)$", block, re.MULTILINE):
        key, value = match.group(1), match.group(2).strip()
        if value in (">", ">-", "|", "|-", ""):
            tail = block[match.end():]
            value = " ".join(line.strip() for line in tail.splitlines() if line.startswith((" ", "\t")))
        fields[key] = value
    return fields


class AgentsAndSkills(unittest.TestCase):
    def test_pack_roles_and_the_entry_skill_exist(self):
        pack = load_json(TS, "pack.json")
        for role, agent in pack["roles"].items():
            plugin, name = agent.split(":", 1)
            if plugin != "asf-typescript":
                continue
            with self.subTest(role=role):
                self.assertTrue(os.path.isfile(os.path.join(TS, "agents", name + ".md")), agent)
        plugin, skill = pack["entrySkill"].split(":", 1)
        self.assertEqual(plugin, "asf-typescript")
        self.assertTrue(os.path.isfile(os.path.join(TS, "skills", skill, "SKILL.md")))

    def test_the_core_implementer_exists_once_the_core_ships_it(self):
        core_agent = os.path.join(_paths.CORE_ROOT, "agents", "implementer.md")
        if not os.path.isfile(core_agent):
            self.skipTest("the core TDD implementer is not on this branch yet")
        self.assertEqual(frontmatter(core_agent)["name"], "implementer")

    def test_agents_are_named_after_their_files_and_cannot_dispatch(self):
        agents = sorted(os.listdir(os.path.join(TS, "agents")))
        self.assertEqual(agents, ["ts-reviewer.md", "ts-tests-writer.md"])
        for name in agents:
            fields = frontmatter(os.path.join(TS, "agents", name))
            with self.subTest(agent=name):
                self.assertEqual(fields["name"], name[:-3])
                self.assertTrue(fields["description"])
                tools = {tool.strip() for tool in fields["tools"].split(",")}
                self.assertIn("LSP", tools)
                self.assertFalse(tools & {"Agent", "Task", "Workflow"})
        reviewer = frontmatter(os.path.join(TS, "agents", "ts-reviewer.md"))
        self.assertNotIn("Write", reviewer["tools"])

    def test_skills_are_named_after_their_directories(self):
        skills = sorted(os.listdir(os.path.join(TS, "skills")))
        self.assertEqual(skills, ["cloudflare-workers", "forge", "react", "ts-feature"])
        for name in skills:
            fields = frontmatter(os.path.join(TS, "skills", name, "SKILL.md"))
            with self.subTest(skill=name):
                self.assertEqual(fields["name"], name)
                self.assertTrue(fields["description"])

    def test_no_name_is_shipped_by_two_plugins(self):
        def names(plugin, sub):
            folder = os.path.join(plugin, sub)
            return {e.split(".")[0] for e in os.listdir(folder)} if os.path.isdir(folder) else set()
        for sub in ("agents", "skills", "workflows"):
            with self.subTest(kind=sub):
                self.assertEqual(names(TS, sub) & (names(DOTNET, sub) | names(_paths.CORE_ROOT, sub)), set())

    def test_entry_skill_sizes_with_the_core_script_and_calls_the_alias(self):
        text = read(os.path.join(TS, "skills", "ts-feature", "SKILL.md"))
        self.assertIn("bin/size.py", text)
        calls = re.findall(r"Workflow\(\{ name: 'asf-typescript:ts-sdd', args: \{[^}]*\} \}\)", text)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call.count("...workflowArgs") == 1 for call in calls), calls)
        self.assertIn("evidence-reconciler", text)


inject = _paths.load_module("ts_inject_pack", os.path.join(_paths.TS_SCRIPTS, "inject-pack.py"))


class Injection(unittest.TestCase):
    def run_mode(self, mode, payload=None, env=None):
        stdin, stdout = io.StringIO(json.dumps(payload or {})), io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "argv", ["inject-pack.py", mode]), \
                mock.patch.dict(os.environ, env or {}, clear=False), contextlib.redirect_stdout(stdout), \
                mock.patch.object(inject, "toolchain_notes", return_value=[]):
            code = inject.main()
        return code, stdout.getvalue()

    def test_session_carries_the_pack_tag_and_the_pointer(self):
        with mock.patch.object(inject, "mark_names_this_pack", return_value=None):
            code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertIn('<asf-pack name="asf-typescript" version="0.2.4" manifest="%s"/>'
                      % os.path.join(TS, "pack.json"), out)
        self.assertIn('<asf-pack-pointer name="asf-typescript"', out)
        self.assertIn("/asf-typescript:ts-feature", out)
        self.assertNotIn("# Rules Contract (TypeScript / JavaScript)", out)

    def test_session_carries_the_contract_when_a_fresh_mark_names_the_pack(self):
        with mock.patch.object(inject, "mark_names_this_pack", return_value=True):
            code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertIn("# Rules Contract (TypeScript / JavaScript)", out)
        self.assertIn("/asf-typescript:ts-feature", out)
        self.assertEqual(out.count("<rules-contract"), 1)

    def test_subagent_gets_the_contract_as_additional_context(self):
        code, out = self.run_mode("subagent")
        self.assertEqual(code, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('<asf-pack name="asf-typescript"', context)
        self.assertIn("## Delegation", context)
        self.assertIn("LSP", context)

    def test_prompt_mode_only_answers_plan_flows(self):
        self.assertEqual(self.run_mode("prompt", {"prompt": "what time is it"})[1], "")
        code, out = self.run_mode("prompt", {"prompt": "/asf-typescript:ts-feature PROJ-1 add a route"})
        self.assertIn("Global Constraints", out)

    def test_session_lists_toolchain_notes_once(self):
        stdin, stdout = io.StringIO("{}"), io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "argv", ["inject-pack.py", "session"]), \
                contextlib.redirect_stdout(stdout), \
                mock.patch.object(inject, "toolchain_notes", return_value=["`node` is not on PATH"]):
            inject.main()
        self.assertEqual(stdout.getvalue().count("`node` is not on PATH"), 1)

    def test_missing_node_is_a_notice_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "package.json"), "w") as handle:
                handle.write("{}")
            notes = inject.toolchain_notes(tmp, which=lambda name: None, start=lambda: False)
        self.assertTrue(any("`node`" in note for note in notes), notes)

    def test_a_project_without_package_json_gets_no_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inject.toolchain_notes(tmp, which=lambda name: None, start=lambda: False), [])

    def test_missing_eslint_cache_starts_the_install_and_says_so(self):
        started = []
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "package.json"), "w") as handle:
                handle.write("{}")
            with mock.patch.dict(os.environ, {"ASF_TS_CACHE_DIR": os.path.join(tmp, "cache")}):
                notes = inject.toolchain_notes(tmp, which=lambda name: "/usr/bin/" + name,
                                               start=lambda: started.append(1) or True)
        self.assertEqual(started, [1])
        self.assertTrue(any("installing ESLint" in note for note in notes), notes)

    def test_hook_process_exits_zero_on_bad_stdin(self):
        proc = subprocess.run([sys.executable, os.path.join(_paths.TS_SCRIPTS, "inject-pack.py"), "subagent"],
                              input="not json", capture_output=True, text=True, env=_paths.hook_env(), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("additionalContext", proc.stdout)


if __name__ == "__main__":
    unittest.main()
