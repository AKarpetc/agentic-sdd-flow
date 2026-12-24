"""Structural lint of the asf-python pack: manifests, hooks, contract, injection and the workflow alias."""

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
PY = _paths.PY_ROOT
DOTNET = _paths.DOTNET_ROOT
TS = _paths.TS_ROOT
SWIFT = os.path.join(ROOT, "plugins", "asf-swift")


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load_json(*parts):
    return json.loads(read(os.path.join(*parts)))


class Manifests(unittest.TestCase):
    def test_plugin_depends_on_the_core_and_declares_pyright(self):
        plugin = load_json(PY, ".claude-plugin", "plugin.json")
        self.assertEqual(plugin["name"], "asf-python")
        self.assertEqual(plugin["version"], "0.2.3")
        self.assertEqual(plugin["dependencies"], ["agentic-sdd-flow"])
        server = plugin["lspServers"]["python"]
        self.assertEqual(server["command"], "pyright-langserver")
        self.assertEqual(server["args"], ["--stdio"])
        self.assertEqual(server["extensionToLanguage"], {".py": "python", ".pyi": "python"})

    def test_marketplace_lists_the_pack_at_its_version(self):
        market = load_json(ROOT, ".claude-plugin", "marketplace.json")
        entry = {p["name"]: p for p in market["plugins"]}["asf-python"]
        self.assertEqual(entry["source"], "./plugins/asf-python")
        self.assertEqual(entry["version"], "0.2.3")

    def test_pack_carries_every_key_the_dotnet_pack_has(self):
        pack = load_json(PY, "pack.json")
        dotnet = load_json(DOTNET, "pack.json")
        self.assertEqual(set(dotnet) - set(pack), set())
        for key in ("sourceGlobs", "excludeGlobs", "gate", "navigation"):
            self.assertIn(key, pack)
        self.assertEqual(pack["name"], "asf-python")
        self.assertEqual(pack["version"], load_json(PY, ".claude-plugin", "plugin.json")["version"])
        self.assertEqual(pack["gate"]["mode"], "advisory")
        for command in ("test", "lint", "typecheck", "coverageDiff", "mutationDiff"):
            self.assertIn(command, pack["commands"])
        self.assertEqual(set(pack["risk"]), set(dotnet["risk"]))
        self.assertEqual(set(pack["riskKeywords"]), set(dotnet["riskKeywords"]))

    def test_priority_sits_between_swift_and_typescript(self):
        priority = load_json(PY, "pack.json")["priority"]
        self.assertLess(priority, load_json(DOTNET, "pack.json")["priority"])
        self.assertGreater(priority, load_json(TS, "pack.json")["priority"])
        if os.path.isfile(os.path.join(SWIFT, "pack.json")):
            self.assertLess(priority, load_json(SWIFT, "pack.json")["priority"])

    def test_gate_sets_follow_the_owner_defaults(self):
        gate = load_json(PY, "pack.json")["gate"]
        self.assertEqual(gate["block"], ["E9", "F", "B", "E722", "S110", "S112", "S602", "ASF100"])
        self.assertEqual(gate["report"], ["BLE", "DTZ", "UP", "ASF101"])
        self.assertLessEqual(gate["budgetSeconds"], 3)

    def test_roles_use_the_core_implementer_and_the_pack_reviewer_and_tests_writer(self):
        roles = load_json(PY, "pack.json")["roles"]
        self.assertEqual(roles["implementer"], "agentic-sdd-flow:implementer")
        self.assertEqual(roles["reviewer"], "asf-python:py-reviewer")
        self.assertEqual(roles["gapTests"], "asf-python:py-tests-writer")
        self.assertEqual(roles["tests"], roles["gapTests"])

    def test_globs_need_no_brace_expansion(self):
        pack = load_json(PY, "pack.json")
        globs = pack["sourceGlobs"] + pack["excludeGlobs"] + pack["testGlobs"] + pack["detect"]
        globs += [g for group in pack["risk"].values() for g in group]
        self.assertEqual([g for g in globs if "{" in g], [], "size.py and trace.py do not expand braces")

    def test_ac_tag_reads_marker_and_method_name_forms(self):
        pattern = re.compile(load_json(PY, "pack.json")["acTag"]["pattern"])
        found = lambda text: [m.group(1) for m in pattern.finditer(text)]
        self.assertEqual(found('@pytest.mark.ac("AC-3")'), ["AC-3"])
        self.assertEqual(found("    @pytest.mark.ac( 'AC-12' )"), ["AC-12"])
        self.assertEqual(found("def test_ac3_rejects_an_empty_body():"), ["ac3"])
        self.assertEqual(found("    async def test_ac14_retries(self) -> None:"), ["ac14"])
        self.assertEqual(found("    # AC-5 is covered elsewhere"), [])
        self.assertEqual(found("def test_parses_ac3_rows():"), [])
        self.assertEqual(found("def test_acme_import():"), [])

    def test_every_plugin_file_the_hooks_name_exists(self):
        hooks = load_json(PY, "hooks", "hooks.json")["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "SubagentStart", "UserPromptSubmit", "PostToolUse", "PreToolUse"})
        self.assertEqual(hooks["PostToolUse"][0]["matcher"], "Write|Edit|MultiEdit")
        self.assertIn("check-ruff.py", hooks["PostToolUse"][0]["hooks"][0]["command"])
        for groups in hooks.values():
            for group in groups:
                for hook in group["hooks"]:
                    match = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\"\s]+)", hook["command"])
                    self.assertIsNotNone(match, hook["command"])
                    self.assertTrue(os.path.isfile(os.path.join(PY, match.group(1))), match.group(1))

    def test_the_pack_carries_the_licence_and_notices(self):
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            self.assertEqual(read(os.path.join(PY, name)), read(os.path.join(ROOT, name)), name)


class Contract(unittest.TestCase):
    text = read(os.path.join(PY, "rules", "RULES-CONTRACT.md"))

    def test_contract_carries_no_evidence_comments_or_weak_markers(self):
        self.assertNotIn("<!--", self.text)
        self.assertNotIn("seen in", self.text)
        self.assertNotIn("(weak", self.text)

    def test_contract_names_its_sections_and_the_ac_forms(self):
        for heading in ("## Structure and modules", "## Typing", "## Errors", "## I/O and side effects",
                        "## Tests", "## What the write gate checks", "## Delegation"):
            self.assertIn(heading, self.text)
        self.assertIn('@pytest.mark.ac("AC-3")', self.text)
        self.assertIn("test_ac3_", self.text)

    def test_typing_exempts_tools_and_scripts_and_the_floor_is_three_nine(self):
        typing = self.text.split("## Typing", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`tools/`", typing)
        self.assertIn("`scripts/`", typing)
        self.assertIn("3.9", self.text)

    def test_delegation_names_the_pack_entry_points(self):
        section = self.text.split("## Delegation", 1)[1]
        for name in ("/asf-python:py-feature", "`py-reviewer`", "`py-tests-writer`", "`py-sdd`"):
            self.assertIn(name, section)


class Alias(unittest.TestCase):
    def test_the_alias_workflow_carries_the_pack_roles_and_text(self):
        pack = load_json(PY, "pack.json")
        alias = read(os.path.join(PY, "workflows", "py-sdd.js"))
        self.assertIn("name: 'py-sdd',", alias)
        self.assertIn("const PACK_ROLES = " + json.dumps(pack["roles"], indent=2), alias)
        self.assertIn("const PACK_TEXT = " + json.dumps(pack["workflowText"], indent=2, ensure_ascii=False), alias)
        self.assertTrue({"review", "scopedReview", "contextSources", "testRun"} <= set(pack["workflowText"]))

    def test_the_alias_carries_no_other_language_wording(self):
        text = json.dumps(load_json(PY, "pack.json")["workflowText"])
        self.assertEqual(re.findall(r"dotnet|roslyn|nuget|csproj|xunit|npm|vitest", text, re.IGNORECASE), [])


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
        pack = load_json(PY, "pack.json")
        for role, agent in pack["roles"].items():
            plugin, name = agent.split(":", 1)
            if plugin == "asf-python":
                with self.subTest(role=role):
                    self.assertTrue(os.path.isfile(os.path.join(PY, "agents", name + ".md")), agent)
        plugin, skill = pack["entrySkill"].split(":", 1)
        self.assertEqual(plugin, "asf-python")
        self.assertTrue(os.path.isfile(os.path.join(PY, "skills", skill, "SKILL.md")))

    def test_agents_are_named_after_their_files_and_cannot_dispatch(self):
        agents = sorted(os.listdir(os.path.join(PY, "agents")))
        self.assertEqual(agents, ["py-reviewer.md", "py-tests-writer.md"])
        for name in agents:
            fields = frontmatter(os.path.join(PY, "agents", name))
            with self.subTest(agent=name):
                self.assertEqual(fields["name"], name[:-3])
                self.assertTrue(fields["description"])
                tools = {tool.strip() for tool in fields["tools"].split(",")}
                self.assertIn("LSP", tools)
                self.assertFalse(tools & {"Agent", "Task", "Workflow"})
        self.assertNotIn("Write", frontmatter(os.path.join(PY, "agents", "py-reviewer.md"))["tools"])

    def test_skills_are_named_after_their_directories(self):
        skills = sorted(os.listdir(os.path.join(PY, "skills")))
        self.assertEqual(skills, ["py-feature", "python-testing"])
        for name in skills:
            fields = frontmatter(os.path.join(PY, "skills", name, "SKILL.md"))
            with self.subTest(skill=name):
                self.assertEqual(fields["name"], name)
                self.assertTrue(fields["description"])

    def test_no_name_is_shipped_by_two_plugins(self):
        def names(plugin, sub):
            folder = os.path.join(plugin, sub)
            return {e.split(".")[0] for e in os.listdir(folder)} if os.path.isdir(folder) else set()
        others = [DOTNET, TS, _paths.CORE_ROOT] + ([SWIFT] if os.path.isdir(SWIFT) else [])
        for sub in ("agents", "skills", "workflows"):
            with self.subTest(kind=sub):
                self.assertEqual(names(PY, sub) & set().union(*(names(p, sub) for p in others)), set())

    def test_entry_skill_sizes_with_the_core_script_and_calls_the_alias(self):
        text = read(os.path.join(PY, "skills", "py-feature", "SKILL.md"))
        self.assertIn("bin/size.py", text)
        calls = re.findall(r"Workflow\(\{ name: 'asf-python:py-sdd', args: \{[^}]*\} \}\)", text)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call.count("...workflowArgs") == 1 for call in calls), calls)
        self.assertIn("evidence-reconciler", text)
        self.assertNotRegex(text, r"npm|asf-typescript|ts-sdd")

    def test_the_testing_skill_covers_both_runners_and_both_ac_forms(self):
        text = read(os.path.join(PY, "skills", "python-testing", "SKILL.md"))
        for needle in ("unittest", "pytest", "tmp_path", "TemporaryDirectory", '@pytest.mark.ac("AC-3")',
                       "test_ac3_", "No network"):
            self.assertIn(needle, text)
        self.assertLess(len(text.splitlines()), 90, "a short skill")


inject = _paths.load_module("py_inject_pack", os.path.join(_paths.PY_SCRIPTS, "inject-pack.py"))


class Injection(unittest.TestCase):
    def run_mode(self, mode, payload=None, notes=()):
        stdin, stdout = io.StringIO(json.dumps(payload or {})), io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "argv", ["inject-pack.py", mode]), \
                contextlib.redirect_stdout(stdout), mock.patch.object(inject, "toolchain_notes", return_value=list(notes)):
            code = inject.main()
        return code, stdout.getvalue()

    def test_session_carries_the_pack_tag_and_the_pointer(self):
        with mock.patch.object(inject, "mark_names_this_pack", return_value=None):
            code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertIn('<asf-pack name="asf-python" version="0.2.3" manifest="%s"/>'
                      % os.path.join(PY, "pack.json"), out)
        self.assertIn('<asf-pack-pointer name="asf-python"', out)
        self.assertIn("/asf-python:py-feature", out)
        self.assertNotIn("# Rules Contract (Python)", out)

    def test_session_carries_the_contract_when_a_fresh_mark_names_the_pack(self):
        with mock.patch.object(inject, "mark_names_this_pack", return_value=True):
            code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertIn("# Rules Contract (Python)", out)
        self.assertIn("/asf-python:py-feature", out)
        self.assertEqual(out.count("<rules-contract"), 1)

    def test_subagent_gets_the_contract_as_additional_context(self):
        code, out = self.run_mode("subagent")
        self.assertEqual(code, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('<asf-pack name="asf-python"', context)
        self.assertIn("## Delegation", context)
        self.assertIn("LSP", context)

    def test_prompt_mode_only_answers_plan_flows(self):
        self.assertEqual(self.run_mode("prompt", {"prompt": "what time is it"})[1], "")
        _, out = self.run_mode("prompt", {"prompt": "/asf-python:py-feature PROJ-1 add a subcommand"})
        self.assertIn("Global Constraints", out)

    def test_session_lists_each_toolchain_note_once(self):
        _, out = self.run_mode("session", notes=["asf-python: `ruff` is not on PATH"])
        self.assertEqual(out.count("`ruff` is not on PATH"), 1)

    def test_missing_ruff_and_pyright_are_notices_for_a_python_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "pyproject.toml"), "w") as handle:
                handle.write("[project]\nname = 'x'\n")
            notes = inject.toolchain_notes(tmp, which=lambda name: None)
        self.assertTrue(any("`ruff`" in note for note in notes), notes)
        self.assertTrue(any("`pyright-langserver`" in note for note in notes), notes)

    def test_a_project_without_python_gets_no_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inject.toolchain_notes(tmp, which=lambda name: None), [])

    def test_hook_process_exits_zero_on_bad_stdin(self):
        proc = subprocess.run([sys.executable, os.path.join(_paths.PY_SCRIPTS, "inject-pack.py"), "subagent"],
                              input="not json", capture_output=True, text=True, env=_paths.hook_env(), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("additionalContext", proc.stdout)


if __name__ == "__main__":
    unittest.main()
