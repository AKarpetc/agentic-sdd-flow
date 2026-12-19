"""Structural lint of the asf-swift pack: manifests, hooks, contract, injection and the workflow alias."""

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
SWIFT = _paths.SWIFT_ROOT
DOTNET = _paths.DOTNET_ROOT
TS = _paths.TS_ROOT


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load_json(*parts):
    return json.loads(read(os.path.join(*parts)))


class Manifests(unittest.TestCase):
    def test_plugin_depends_on_the_core_and_declares_sourcekit_lsp(self):
        plugin = load_json(SWIFT, ".claude-plugin", "plugin.json")
        self.assertEqual(plugin["name"], "asf-swift")
        self.assertEqual(plugin["version"], "0.1.1")
        self.assertEqual(plugin["dependencies"], ["agentic-sdd-flow"])
        server = plugin["lspServers"]["swift"]
        self.assertEqual(server["command"], "xcrun")
        self.assertEqual(server["args"], ["sourcekit-lsp"])
        self.assertEqual(server["extensionToLanguage"], {".swift": "swift"})

    def test_marketplace_lists_the_pack_at_its_version(self):
        market = load_json(ROOT, ".claude-plugin", "marketplace.json")
        entry = {p["name"]: p for p in market["plugins"]}["asf-swift"]
        self.assertEqual(entry["source"], "./plugins/asf-swift")
        self.assertEqual(entry["version"], "0.1.1")

    def test_pack_carries_every_key_the_dotnet_pack_has(self):
        pack = load_json(SWIFT, "pack.json")
        dotnet = load_json(DOTNET, "pack.json")
        self.assertEqual(set(dotnet) - set(pack), set())
        for key in ("sourceGlobs", "excludeGlobs", "gate", "navigation"):
            self.assertIn(key, pack)
        self.assertEqual(pack["name"], "asf-swift")
        self.assertEqual(pack["version"], load_json(SWIFT, ".claude-plugin", "plugin.json")["version"])
        self.assertEqual(pack["gate"]["mode"], "advisory")
        self.assertEqual(pack["maxParallel"], 1)
        for command in ("build", "test", "coverageDiff", "mutationDiff"):
            self.assertIn(command, pack["commands"])
        self.assertEqual(set(pack["risk"]), set(dotnet["risk"]))
        self.assertEqual(set(pack["riskKeywords"]), set(dotnet["riskKeywords"]))

    def test_priority_sits_below_dotnet_and_above_typescript(self):
        swift = load_json(SWIFT, "pack.json")["priority"]
        self.assertLess(swift, load_json(DOTNET, "pack.json")["priority"])
        self.assertGreater(swift, load_json(TS, "pack.json")["priority"])

    def test_commands_reach_scripts_the_pack_ships(self):
        commands = load_json(SWIFT, "pack.json")["commands"]
        for name, command in commands.items():
            for rel in re.findall(r"\{packRoot\}/([^\s\"']+)", command):
                with self.subTest(command=name):
                    self.assertTrue(os.path.isfile(os.path.join(SWIFT, rel)), rel)

    def test_roles_use_the_core_implementer_and_the_pack_reviewer_and_tests_writer(self):
        roles = load_json(SWIFT, "pack.json")["roles"]
        self.assertEqual(roles["implementer"], "agentic-sdd-flow:implementer")
        self.assertEqual(roles["reviewer"], "asf-swift:swift-reviewer")
        self.assertEqual(roles["gapTests"], "asf-swift:swift-tests-writer")
        self.assertEqual(roles["tests"], roles["gapTests"])

    def test_globs_need_no_brace_expansion(self):
        pack = load_json(SWIFT, "pack.json")
        globs = pack["sourceGlobs"] + pack["excludeGlobs"] + pack["testGlobs"]
        globs += [g for group in pack["risk"].values() for g in group]
        self.assertEqual([g for g in globs if "{" in g], [], "size.py and trace.py do not expand braces")

    def test_ac_tag_reads_ids_from_xctest_names_and_swift_testing_titles(self):
        pattern = re.compile(load_json(SWIFT, "pack.json")["acTag"]["pattern"])
        found = lambda text: [m.group(1) for m in pattern.finditer(text)]
        self.assertEqual(found("    func test_AC3_returns409WhenTheSlotIsTaken() throws {"), ["AC3"])
        self.assertEqual(found("    func testAC12RejectsAnExpiredToken() {"), ["AC12"])
        self.assertEqual(found('    @Test("AC-3: returns 409 when the slot is taken")'), ["AC-3"])
        self.assertEqual(found("    // AC-5 is covered elsewhere"), [])
        self.assertEqual(found("    func testReturns200ForAC7Data() {"), [])

    def test_every_plugin_file_the_hooks_name_exists(self):
        hooks = load_json(SWIFT, "hooks", "hooks.json")["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "SubagentStart", "UserPromptSubmit", "PostToolUse", "PreToolUse"})
        self.assertEqual(hooks["PostToolUse"][0]["matcher"], "Write|Edit|MultiEdit")
        self.assertIn("check-swift.py", hooks["PostToolUse"][0]["hooks"][0]["command"])
        for groups in hooks.values():
            for group in groups:
                for hook in group["hooks"]:
                    match = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\"\s]+)", hook["command"])
                    self.assertIsNotNone(match, hook["command"])
                    self.assertTrue(os.path.isfile(os.path.join(SWIFT, match.group(1))), match.group(1))

    def test_the_pack_carries_the_licence_and_notices(self):
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            self.assertEqual(read(os.path.join(SWIFT, name)), read(os.path.join(ROOT, name)), name)


class Contract(unittest.TestCase):
    text = read(os.path.join(SWIFT, "rules", "RULES-CONTRACT.md"))

    def test_contract_carries_no_evidence_comments(self):
        self.assertNotIn("<!--", self.text)
        self.assertNotIn("seen in", self.text)

    def test_contract_names_its_sections_and_the_ac_forms(self):
        for heading in ("## Structure", "## Types and value semantics", "## Concurrency", "## SwiftUI and UIKit",
                        "## Errors", "## Persistence", "## Dependency injection", "## Tests",
                        "## What the write gate checks", "## Delegation"):
            self.assertIn(heading, self.text)
        self.assertIn("test_AC3_", self.text)
        self.assertIn('@Test("AC-3: ', self.text)

    def test_weak_rules_are_left_out(self):
        self.assertNotIn("`try?` only where", self.text)
        self.assertNotIn("Prefer `#require`/`XCTUnwrap` over `!`", self.text)

    def test_delegation_names_the_pack_entry_points(self):
        section = self.text.split("## Delegation", 1)[1]
        for name in ("/asf-swift:swift-feature", "`swift-reviewer`", "`swift-tests-writer`", "`ios-build`",
                     "`ios-e2e`"):
            self.assertIn(name, section)


class Alias(unittest.TestCase):
    def test_the_alias_workflow_carries_the_pack_roles_and_text(self):
        pack = load_json(SWIFT, "pack.json")
        alias = read(os.path.join(SWIFT, "workflows", "swift-sdd.js"))
        self.assertIn("name: 'swift-sdd',", alias)
        self.assertIn("const PACK_ROLES = " + json.dumps(pack["roles"], indent=2), alias)
        self.assertIn("const PACK_TEXT = " + json.dumps(pack["workflowText"], indent=2, ensure_ascii=False), alias)
        self.assertTrue({"review", "scopedReview", "contextSources", "testRun"} <= set(pack["workflowText"]))

    def test_the_alias_carries_no_wording_of_another_language(self):
        text = json.dumps(load_json(SWIFT, "pack.json")["workflowText"])
        self.assertEqual(re.findall(r"dotnet|roslyn|nuget|csproj|xunit|npm|vitest|eslint", text, re.IGNORECASE), [])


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
        pack = load_json(SWIFT, "pack.json")
        for role, agent in pack["roles"].items():
            plugin, name = agent.split(":", 1)
            if plugin == "asf-swift":
                with self.subTest(role=role):
                    self.assertTrue(os.path.isfile(os.path.join(SWIFT, "agents", name + ".md")), agent)
        plugin, skill = pack["entrySkill"].split(":", 1)
        self.assertEqual(plugin, "asf-swift")
        self.assertTrue(os.path.isfile(os.path.join(SWIFT, "skills", skill, "SKILL.md")))

    def test_agents_are_named_after_their_files_and_cannot_dispatch(self):
        agents = sorted(os.listdir(os.path.join(SWIFT, "agents")))
        self.assertEqual(agents, ["swift-reviewer.md", "swift-tests-writer.md"])
        for name in agents:
            fields = frontmatter(os.path.join(SWIFT, "agents", name))
            with self.subTest(agent=name):
                self.assertEqual(fields["name"], name[:-3])
                self.assertTrue(fields["description"])
                tools = {tool.strip() for tool in fields["tools"].split(",")}
                self.assertIn("LSP", tools)
                self.assertFalse(tools & {"Agent", "Task", "Workflow"})
        self.assertNotIn("Write", frontmatter(os.path.join(SWIFT, "agents", "swift-reviewer.md"))["tools"])

    def test_the_reviewer_checks_what_the_owner_left_out_of_the_gate(self):
        text = read(os.path.join(SWIFT, "agents", "swift-reviewer.md"))
        for item in ("Thread.sleep", "86 400", "project.pbxproj", "@MainActor", "test_AC3_"):
            self.assertIn(item, text)

    def test_skills_are_named_after_their_directories(self):
        skills = sorted(os.listdir(os.path.join(SWIFT, "skills")))
        self.assertEqual(skills, ["ios-build", "ios-debug", "ios-e2e", "ios-run", "ios-screenshots", "swift-feature"])
        for name in skills:
            fields = frontmatter(os.path.join(SWIFT, "skills", name, "SKILL.md"))
            with self.subTest(skill=name):
                self.assertEqual(fields["name"], name)
                self.assertTrue(fields["description"])

    def test_no_name_is_shipped_by_two_plugins(self):
        def names(plugin, sub):
            folder = os.path.join(plugin, sub)
            return {e.split(".")[0] for e in os.listdir(folder)} if os.path.isdir(folder) else set()
        others = (DOTNET, TS, _paths.CORE_ROOT)
        for sub in ("agents", "skills", "workflows"):
            with self.subTest(kind=sub):
                self.assertEqual(names(SWIFT, sub) & set().union(*(names(p, sub) for p in others)), set())

    def test_entry_skill_sizes_with_the_core_script_and_calls_the_alias(self):
        text = read(os.path.join(SWIFT, "skills", "swift-feature", "SKILL.md"))
        self.assertIn("bin/size.py", text)
        calls = re.findall(r"Workflow\(\{ name: 'asf-swift:swift-sdd', args: \{[^}]*\} \}\)", text)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call.count("...workflowArgs") == 1 for call in calls), calls)
        self.assertIn("evidence-reconciler", text)
        self.assertIn("xcodegen generate", text)
        self.assertEqual(re.findall(r"\bnpm\b|typecheck|wrangler|ts-sdd|ts-reviewer", text), [])


inject = _paths.load_module("swift_inject_pack", os.path.join(_paths.SWIFT_SCRIPTS, "inject-pack.py"))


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
        self.assertIn('<asf-pack name="asf-swift" version="0.1.1" manifest="%s"/>'
                      % os.path.join(SWIFT, "pack.json"), out)
        self.assertIn('<asf-pack-pointer name="asf-swift"', out)
        self.assertIn("/asf-swift:swift-feature", out)
        self.assertNotIn("# Rules Contract (Swift)", out)

    def test_session_carries_the_contract_when_a_fresh_mark_names_the_pack(self):
        with mock.patch.object(inject, "mark_names_this_pack", return_value=True):
            code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertIn("# Rules Contract (Swift)", out)
        self.assertIn("/asf-swift:swift-feature", out)
        self.assertEqual(out.count("<rules-contract"), 1)

    def test_subagent_gets_the_contract_as_additional_context(self):
        code, out = self.run_mode("subagent")
        self.assertEqual(code, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('<asf-pack name="asf-swift"', context)
        self.assertIn("## Delegation", context)
        self.assertIn("sourcekit-lsp", context)
        self.assertIn("one `xcodebuild` at a time", context)

    def test_prompt_mode_only_answers_plan_flows(self):
        self.assertEqual(self.run_mode("prompt", {"prompt": "what time is it"})[1], "")
        code, out = self.run_mode("prompt", {"prompt": "/asf-swift:swift-feature PROJ-1 add a screen"})
        self.assertIn("Global Constraints", out)

    def test_a_project_without_swift_markers_gets_no_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inject.toolchain_notes(tmp, which=lambda name: None, find=lambda tool: None), [])

    def test_missing_tools_are_notices_not_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("project.yml", "name: App\n"), (".swiftlint.yml", "disabled_rules: []\n")):
                with open(os.path.join(tmp, name), "w") as handle:
                    handle.write(text)
            notes = inject.toolchain_notes(tmp, which=lambda name: None, find=lambda tool: None)
        joined = "\n".join(notes)
        for tool in ("`xcrun`", "`xcodegen`", "`swiftlint`", "sourcekit-lsp"):
            self.assertIn(tool, joined)
        self.assertTrue(all(note.startswith("asf-swift: ") for note in notes))

    def test_a_complete_toolchain_gives_no_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "Package.swift"), "w") as handle:
                handle.write("// swift-tools-version:5.9\n")
            notes = inject.toolchain_notes(tmp, which=lambda name: "/usr/bin/" + name,
                                           find=lambda tool: "/usr/bin/" + tool)
        self.assertEqual(notes, [])

    def test_hook_process_exits_zero_on_bad_stdin(self):
        proc = subprocess.run([sys.executable, os.path.join(_paths.SWIFT_SCRIPTS, "inject-pack.py"), "subagent"],
                              input="not json", capture_output=True, text=True, env=_paths.hook_env(), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("additionalContext", proc.stdout)


if __name__ == "__main__":
    unittest.main()
