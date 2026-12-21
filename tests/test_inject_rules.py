import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths
import active_pack
import asf_config

inject_rules = _paths.load_module("inject_rules", os.path.join(_paths.CORE_SCRIPTS, "inject-rules.py"))
inject_pack = _paths.load_module("inject_pack", os.path.join(_paths.DOTNET_SCRIPTS, "inject-pack.py"))


class InjectorCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)
        patch = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.root}, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        note = mock.patch.object(inject_pack, "navigator_note", return_value="")
        note.start()
        self.addCleanup(note.stop)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def run_mode(self, mode, payload=None, raw=None, module=None):
        module = module or inject_rules
        stdin = io.StringIO(raw if raw is not None else json.dumps(payload or {}))
        stdout = io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "argv", ["inject.py", mode]):
            with contextlib.redirect_stdout(stdout):
                code = module.main()
        return code, stdout.getvalue()

    def run_pack(self, mode, payload=None, raw=None):
        return self.run_mode(mode, payload, raw, module=inject_pack)


class SessionMode(InjectorCase):
    def test_contract_and_overlay_are_injected_once(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"overlayContract": "docs/OVERLAY-CONTRACT.md"}))
        overlay = self.write("docs/OVERLAY-CONTRACT.md", "# Overlay\n\nThe billing service owns invoices.\n")
        code, out = self.run_mode("session")
        self.assertEqual(code, 0)
        self.assertEqual(out.count('<core-contract enforcement="mandatory">'), 1)
        self.assertEqual(out.count("<overlay-contract source=\"%s\">" % overlay), 1)
        self.assertIn("The billing service owns invoices.", out)
        self.assertIn("</overlay-contract>", out)
        self.assertIn("# Core Contract", out)
        self.assertIn("agentic-sdd-flow plugin root: %s" % _paths.CORE_ROOT, out)
        self.assertIn("/agentic-sdd-flow:feature", out)
        self.assertTrue(out.rstrip().endswith("</core-contract>"))

    def test_pack_session_carries_the_pack_tag_and_a_pointer_without_a_mark(self):
        code, out = self.run_pack("session")
        self.assertEqual(code, 0)
        manifest = os.path.join(_paths.DOTNET_ROOT, "pack.json")
        self.assertTrue(out.startswith('<asf-pack name="asf-dotnet" version="0.5.1" manifest="%s"/>\n'
                                       '<asf-pack-pointer name="asf-dotnet"' % manifest))
        self.assertIn("/asf-dotnet:dotnet-feature", out)
        self.assertNotIn("# Rules Contract", out)

    def test_pack_session_carries_the_pack_tag_and_the_dotnet_contract_without_the_overlay(self):
        self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        with mock.patch.object(inject_pack, "mark_names_this_pack", return_value=True):
            code, out = self.run_pack("session")
        self.assertEqual(code, 0)
        manifest = os.path.join(_paths.DOTNET_ROOT, "pack.json")
        self.assertTrue(out.startswith('<asf-pack name="asf-dotnet" version="0.5.1" manifest="%s"/>' % manifest))
        self.assertEqual(out.count('<rules-contract enforcement="mandatory">'), 1)
        self.assertIn("# Rules Contract", out)
        self.assertIn("asf-dotnet plugin root: %s" % _paths.DOTNET_ROOT, out)
        self.assertIn("/asf-dotnet:dotnet-feature", out)
        self.assertNotIn("overlay fact", out)
        self.assertTrue(out.rstrip().endswith("</rules-contract>"))

    def test_session_points_at_an_overlay_claude_code_already_loads_from_claude_rules(self):
        overlay = self.write(".claude/rules/OVERLAY-CONTRACT.md", "# Overlay\n\nThe billing service owns invoices.\n")
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"routing": {"default": "quick", "maxAutoTier": "mix"}}))
        _, session = self.run_mode("session")
        self.assertIn('<overlay-contract source="%s" loaded-by="claude-code"/>' % overlay, session)
        self.assertNotIn("The billing service owns invoices.", session)
        self.assertIn("<routing-policy", session)
        _, prompt = self.run_mode("prompt", {"prompt": "execute the plan"})
        self.assertIn("The billing service owns invoices.", prompt)
        code, out = self.run_mode("subagent")
        self.assertIn("The billing service owns invoices.", json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_no_overlay_block_without_an_overlay_file(self):
        _, out = self.run_mode("session")
        self.assertIn("# Core Contract", out)
        self.assertNotIn("<overlay-contract", out)

    def test_overlay_path_comes_from_config(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"overlayContract": "docs/OVERLAY.md"}))
        overlay = self.write("docs/OVERLAY.md", "custom overlay body")
        _, out = self.run_mode("session")
        self.assertIn("<overlay-contract source=\"%s\">" % overlay, out)
        self.assertIn("custom overlay body", out)

    def test_project_extensions_are_listed_for_the_session_and_plan_prompts(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"extensions": {
            "texts": "team-voice", "onDone": ["open-mr"], "extraReviewers": [], "testing": "env-testing"}}))
        _, session = self.run_mode("session")
        self.assertIn('<project-extensions source=', session)
        self.assertIn('"texts": "team-voice"', session)
        self.assertIn('"onDone": [\n    "open-mr"\n  ]', session)
        self.assertNotIn('"extraReviewers"', session)
        _, prompt = self.run_mode("prompt", {"prompt": "execute the plan"})
        self.assertIn('"testing": "env-testing"', prompt)
        _, sub = self.run_mode("subagent")
        self.assertNotIn("<project-extensions", json.loads(sub)["hookSpecificOutput"]["additionalContext"])

    def test_no_extensions_block_without_extensions(self):
        _, out = self.run_mode("session")
        self.assertNotIn("<project-extensions", out)

    def test_extension_contracts_ride_along_with_the_overlay_once(self):
        overlay = self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        team = self.write("docs/TEAM-RULES.md", "team fact")
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"extensions": {
            "contracts": [".claude/rules/OVERLAY-CONTRACT.md", "docs/TEAM-RULES.md"]}}))
        _, sub = self.run_mode("subagent")
        context = json.loads(sub)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(context.count("overlay fact"), 1)
        self.assertIn('<overlay-contract source="%s">\nteam fact' % team, context)
        _, session = self.run_mode("session")
        self.assertIn('<overlay-contract source="%s" loaded-by="claude-code"/>' % overlay, session)
        self.assertIn("team fact", session)

    def test_navigator_warning_is_surfaced(self):
        with mock.patch.object(inject_pack, "navigator_note", return_value="Roslyn navigator: WARN"):
            _, out = self.run_pack("session")
        self.assertIn("Roslyn navigator: WARN", out)

    def test_invalid_stdin_still_injects(self):
        code, out = self.run_mode("session", raw="garbage")
        self.assertEqual(code, 0)
        self.assertIn("# Core Contract", out)
        code, out = self.run_pack("session", raw="garbage")
        self.assertEqual(code, 0)
        self.assertIn("<asf-pack-pointer", out)


class ScopedContracts(InjectorCase):
    """An `extensions.contracts` entry with `paths` rides along only when the run's files match one glob."""

    def setUp(self):
        super().setUp()
        self.write("docs/TEAM-RULES.md", "team fact")
        self.write("docs/SQL-RULES.md", "sql fact")
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"extensions": {"contracts": [
            "docs/TEAM-RULES.md", {"path": "docs/SQL-RULES.md", "paths": ["**/*.sql", "db/**"]}]}}))

    def context(self):
        _, sub = self.run_mode("subagent")
        return json.loads(sub)["hookSpecificOutput"]["additionalContext"]

    def mark(self, files, now=None):
        active_pack.write(self.root, "run-1", ["asf-dotnet"], files, now=now)

    def test_scoped_contract_is_inserted_when_a_run_file_matches(self):
        self.mark(["src/App.cs", "db/migrations/001_init.sql"])
        context = self.context()
        self.assertIn("sql fact", context)
        self.assertIn("team fact", context)

    def test_scoped_contract_is_skipped_when_no_run_file_matches(self):
        self.mark(["src/App.cs", "docs/notes.md"])
        context = self.context()
        self.assertNotIn("sql fact", context)
        self.assertIn("team fact", context)
        _, session = self.run_mode("session")
        self.assertNotIn("sql fact", session)

    def test_every_contract_is_inserted_without_a_mark(self):
        context = self.context()
        self.assertIn("sql fact", context)
        self.assertIn("team fact", context)

    def test_every_contract_is_inserted_when_the_mark_has_no_files(self):
        self.mark([])
        self.assertIn("sql fact", self.context())

    def test_a_stale_mark_scopes_nothing(self):
        self.mark(["src/App.cs"], now=datetime.now(timezone.utc) - timedelta(hours=7))
        self.assertIn("sql fact", self.context())

    def test_an_absolute_run_file_is_matched_relative_to_the_checkout(self):
        self.mark([os.path.join(self.root, "src", "query.sql")])
        self.assertIn("sql fact", self.context())

    def test_non_string_run_files_are_ignored(self):
        mark = {"runId": "run-1", "packs": ["asf-dotnet"], "files": [3, None, ["db"], "db/seed.txt"]}
        with mock.patch.object(inject_rules.active_pack, "read", return_value=mark):
            self.assertEqual(inject_rules.run_files(self.root), ["db/seed.txt"])
        mark["files"] = [3, None]
        with mock.patch.object(inject_rules.active_pack, "read", return_value=mark):
            self.assertIsNone(inject_rules.run_files(self.root))

    def test_an_absolute_run_file_through_a_symlink_is_matched_relative_to_the_checkout(self):
        links = tempfile.TemporaryDirectory()
        self.addCleanup(links.cleanup)
        link = os.path.join(links.name, "checkout")
        os.symlink(self.root, link)
        self.mark([os.path.join(link, "db", "seed.txt")])
        self.assertEqual(inject_rules.run_files(self.root), ["db/seed.txt"])
        self.assertIn("sql fact", self.context())

    def test_the_extensions_docs_show_a_scoped_contract_the_config_reads(self):
        for name in ("extensions.md", "extensions.ru.md"):
            with self.subTest(doc=name):
                with open(os.path.join(_paths.REPO_ROOT, "docs", name), encoding="utf-8") as handle:
                    text = handle.read()
                example = json.loads(text.split("```json\n", 1)[1].split("```", 1)[0])
                extensions, warnings = asf_config.extensions_config(example)
                self.assertEqual(warnings, [])
                scoped = [entry for entry in extensions["contracts"] if entry["paths"]]
                self.assertEqual(len(scoped), 1)
                self.assertIn('{ "path": ..., "paths": [globs] }', text)

    def test_read_only_agents_get_the_scoped_paths_only(self):
        self.mark(["src/App.cs"])
        _, sub = self.run_mode("subagent", {"agent_type": "agentic-sdd-flow:findings-verifier"})
        context = json.loads(sub)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(os.path.join(self.root, "docs", "TEAM-RULES.md"), context)
        self.assertNotIn("SQL-RULES.md", context)


class PromptMode(InjectorCase):
    TRIGGERS = [
        "please run the dotnet-sdd workflow on temp/plans/x.md",
        "execute the plan",
        "выполни план из temp/plans",
        "/asf-dotnet:dotnet-feature PROJ-1 add endpoint",
        "/agentic-sdd-flow:feature PROJ-1 add endpoint",
        "ultracode implement the brands endpoint",
        "use superpowers:writing-plans for this",
        "architecture-design for the outbox",
    ]

    def test_plan_flow_prompts_get_the_controller_contract(self):
        for prompt in self.TRIGGERS:
            with self.subTest(prompt=prompt):
                code, out = self.run_mode("prompt", {"prompt": prompt})
                self.assertEqual(code, 0)
                self.assertIn("You are the controller.", out)
                self.assertIn("# Core Contract", out)
                code, out = self.run_pack("prompt", {"prompt": prompt})
                self.assertEqual(code, 0)
                self.assertIn("# Rules Contract", out)

    def test_ordinary_prompts_are_left_alone(self):
        for prompt in ("fix the typo in README", "what does this handler do?", ""):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.run_mode("prompt", {"prompt": prompt}), (0, ""))
                self.assertEqual(self.run_pack("prompt", {"prompt": prompt}), (0, ""))

    def test_overlay_rides_along_in_prompt_mode(self):
        self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        _, out = self.run_mode("prompt", {"prompt": "execute the plan"})
        self.assertIn("overlay fact", out)


class SubagentMode(InjectorCase):
    def test_emits_additional_context_json(self):
        self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        code, out = self.run_mode("subagent", {"agent_type": "asf-dotnet:code-reviewer"})
        self.assertEqual(code, 0)
        core = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(core["hookEventName"], "SubagentStart")
        self.assertIn('<core-contract enforcement="mandatory">', core["additionalContext"])
        self.assertIn("overlay fact", core["additionalContext"])
        self.assertIn("# Core Contract", core["additionalContext"])
        code, out = self.run_pack("subagent", {"agent_type": "asf-dotnet:code-reviewer"})
        self.assertEqual(code, 0)
        block = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(block["hookEventName"], "SubagentStart")
        context = block["additionalContext"]
        self.assertTrue(context.startswith('<asf-pack name="asf-dotnet"'))
        self.assertIn('<rules-contract enforcement="mandatory">', context)
        self.assertIn("## Roslyn access", context)
        self.assertIn(os.path.join(_paths.DOTNET_ROOT, "bin", "roslyn-query.py"), context)
        self.assertNotIn("overlay fact", context)
        self.assertIn("# Rules Contract", context)
        self.assertIn("## Working budget", context)
        self.assertIn("dotnet --version", context)
        self.assertIn("timeout: 120000", context)
        self.assertLess(context.index("## Working budget"), context.index("# Rules Contract"))

    def test_budget_is_for_agents_only(self):
        _, session = self.run_pack("session")
        _, prompt = self.run_pack("prompt", {"prompt": "execute the plan"})
        self.assertNotIn("## Working budget", session)
        self.assertNotIn("## Working budget", prompt)

    def test_default_mode_is_subagent(self):
        stdin = io.StringIO("{}")
        stdout = io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "argv", ["inject-pack.py"]):
            with contextlib.redirect_stdout(stdout):
                inject_pack.main()
        self.assertEqual(json.loads(stdout.getvalue())["hookSpecificOutput"]["hookEventName"], "SubagentStart")


PACK_INJECTORS = {
    "asf-dotnet": inject_pack,
    "asf-python": _paths.load_module("py_inject_scope", os.path.join(_paths.PY_SCRIPTS, "inject-pack.py")),
    "asf-typescript": _paths.load_module("ts_inject_scope", os.path.join(_paths.TS_SCRIPTS, "inject-pack.py")),
    "asf-swift": _paths.load_module("swift_inject_scope", os.path.join(_paths.SWIFT_SCRIPTS, "inject-pack.py")),
}
POINTER_AGENTS = ("agentic-sdd-flow:findings-verifier", "agentic-sdd-flow:plan-reviewer",
                  "agentic-sdd-flow:evidence-reconciler")


class ReadOnlyAgents(InjectorCase):
    """The core's read-only agents get the paths of the contracts, not their text."""

    def context(self, module, agent_type):
        with mock.patch.object(module, "toolchain_notes", return_value=[], create=True):
            _, out = self.run_mode("subagent", {"agent_type": agent_type}, module=module)
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]

    def test_the_core_points_a_read_only_agent_at_its_contract_and_overlay(self):
        overlay = self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        for agent_type in POINTER_AGENTS:
            with self.subTest(agent_type):
                context = self.context(inject_rules, agent_type)
                self.assertIn(os.path.join(_paths.CORE_ROOT, "rules", "CORE-CONTRACT.md"), context)
                self.assertIn(overlay, context)
                self.assertIn("agentic-sdd-flow plugin root: %s" % _paths.CORE_ROOT, context)
                self.assertNotIn("# Core Contract", context)
                self.assertNotIn("overlay fact", context)

    def test_every_pack_points_a_read_only_agent_at_its_rules_contract(self):
        for name, module in PACK_INJECTORS.items():
            with self.subTest(name):
                context = self.context(module, "agentic-sdd-flow:findings-verifier")
                self.assertTrue(context.startswith('<asf-pack name="%s"' % name))
                self.assertIn(os.path.join(_paths.REPO_ROOT, "plugins", name, "rules", "RULES-CONTRACT.md"), context)
                self.assertNotIn("# Rules Contract", context)
                full = self.context(module, "asf-dotnet:code-reviewer")
                self.assertIn("# Rules Contract", full)
                self.assertLess(len(context), len(full) // 2)

    def test_the_dotnet_pointer_keeps_the_roslyn_access(self):
        self.assertIn("## Roslyn access", self.context(inject_pack, "agentic-sdd-flow:plan-reviewer"))

    def test_other_or_unprefixed_agents_get_the_full_contract(self):
        self.write(".claude/rules/OVERLAY-CONTRACT.md", "overlay fact")
        for agent_type in ("findings-verifier", "plan-reviewer", "agentic-sdd-flow:implementer", "", None):
            with self.subTest(agent_type):
                context = self.context(inject_rules, agent_type)
                self.assertIn("# Core Contract", context)
                self.assertIn("overlay fact", context)


class NavigatorNote(unittest.TestCase):
    def note_for(self, listing):
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=listing, stderr="")
        with mock.patch.object(inject_pack.subprocess, "run", return_value=completed):
            return inject_pack.navigator_note()

    def test_current_version_is_silent(self):
        for version in ("0.8.0", "0.9.3", "0.10.1", "1.0.0"):
            with self.subTest(version=version):
                self.assertEqual(self.note_for("cwm.roslynnavigator   %s   cwm-roslyn-navigator\n" % version), "")

    def test_old_version_warns(self):
        note = self.note_for("cwm.roslynnavigator   0.7.2   cwm-roslyn-navigator\n")
        self.assertIn("0.7.2 is below 0.8.0", note)
        self.assertIn("dotnet tool update", note)

    def test_missing_tool_is_reported(self):
        self.assertIn("not installed", self.note_for("Package Id   Version   Commands\n"))

    def test_missing_dotnet_is_reported(self):
        with mock.patch.object(inject_pack.subprocess, "run", side_effect=OSError("no dotnet")):
            self.assertIn("`dotnet` not found", inject_pack.navigator_note())


class HookProcess(unittest.TestCase):
    """The script as the SessionStart hook runs it: a real subprocess with stdin JSON."""

    def test_session_mode_prints_the_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".claude"))
            os.makedirs(os.path.join(tmp, "docs"))
            with open(os.path.join(tmp, ".claude", "agentic-sdd-flow.json"), "w") as handle:
                handle.write('{"overlayContract": "docs/OVERLAY-CONTRACT.md"}')
            with open(os.path.join(tmp, "docs", "OVERLAY-CONTRACT.md"), "w") as handle:
                handle.write("overlay fact")
            proc = subprocess.run([sys.executable, os.path.join(_paths.CORE_SCRIPTS, "inject-rules.py"), "session"],
                                  input="{}", capture_output=True, text=True,
                                  env=_paths.hook_env(CLAUDE_PROJECT_DIR=tmp), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.count("<core-contract"), 1)
        self.assertEqual(proc.stdout.count("<overlay-contract"), 1)
        self.assertIn("overlay fact", proc.stdout)


if __name__ == "__main__":
    unittest.main()
