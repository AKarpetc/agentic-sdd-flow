"""Session pointer of the four language packs and the full contract on the session's first write to a pack."""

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

PACKS = {
    "asf-dotnet": _paths.DOTNET_ROOT,
    "asf-typescript": _paths.TS_ROOT,
    "asf-python": _paths.PY_ROOT,
    "asf-swift": _paths.SWIFT_ROOT,
}
SOURCES = {"asf-dotnet": "a.cs", "asf-typescript": "a.ts", "asf-python": "a.py", "asf-swift": "a.swift"}
DOTNET_GLOBS = ["**/*.cs", "**/*.csproj", "**/*.razor", "**/*.cshtml", "**/*.sql"]
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

resolve = _paths.load_module("resolve_for_session", os.path.join(_paths.CORE_BIN, "resolve.py"))


def manifest(pack):
    with open(os.path.join(PACKS[pack], "pack.json"), encoding="utf-8") as handle:
        return json.load(handle)


class PackHookCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.project = os.path.join(self.root, "project")
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.project)

    def put_mark(self, packs):
        path = os.path.join(self.project, ".superpowers", "sdd", "active-pack.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        now = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime(TIME_FORMAT)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"runId": "run-1", "packs": packs, "files": [], "startedAt": now, "updatedAt": now}, handle)

    def run_hook(self, pack, mode, payload, raw=None, state=None):
        script = os.path.join(PACKS[pack], "scripts", "inject-pack.py")
        env = _paths.hook_env(GIT_CEILING_DIRECTORIES=self.root, PATH="/usr/bin:/bin",
                              ASF_STATE_DIR=state or self.state, CLAUDE_PROJECT_DIR=self.project)
        proc = subprocess.run([sys.executable, script, mode], input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, env=env, cwd=self.root, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        return proc.stdout

    def session(self, pack, session_id="s1"):
        return self.run_hook(pack, "session", {"cwd": self.project, "session_id": session_id})

    def edit(self, pack, path, session_id="s1", tool="Edit", **extra):
        payload = {"cwd": self.project, "tool_name": tool, "tool_input": {"file_path": path}}
        if session_id is not None:
            payload["session_id"] = session_id
        payload.update(extra)
        return self.run_hook(pack, "pretool", payload)

    def skill(self, pack, name, session_id="s1"):
        return self.run_hook(pack, "pretool", {"cwd": self.project, "session_id": session_id,
                                               "tool_name": "Skill", "tool_input": {"skill": name}})

    def full_block(self, pack):
        """What the session printed before the pointer: the full block after the `<asf-pack/>` tag line."""
        self.put_mark([pack])
        out = self.session(pack, session_id="other-session")
        os.remove(os.path.join(self.project, ".superpowers", "sdd", "active-pack.json"))
        tag, _, block = out.partition("\n")
        self.assertTrue(tag.startswith('<asf-pack name="%s"' % pack), out[:200])
        return block

    def context(self, out):
        output = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", output)
        return output["additionalContext"]


class SessionPointer(PackHookCase):
    def test_session_without_a_mark_carries_the_tag_and_a_short_pointer_instead_of_the_contract(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                out = self.session(pack)
                data = manifest(pack)
                tag, _, rest = out.partition("\n")
                self.assertEqual(tag, '<asf-pack name="%s" version="%s" manifest="%s"/>'
                                 % (pack, data["version"], os.path.join(PACKS[pack], "pack.json")))
                opening = '<asf-pack-pointer name="%s" version="%s">' % (pack, data["version"])
                self.assertTrue(rest.startswith(opening), rest[:200])
                pointer = rest[:rest.index("</asf-pack-pointer>") + len("</asf-pack-pointer>")]
                self.assertLessEqual(len(pointer.encode("utf-8")), 600, pointer)
                self.assertIn(os.path.join(PACKS[pack], "rules", "RULES-CONTRACT.md"), pointer)
                self.assertIn("/" + data["entrySkill"], pointer)
                self.assertIn("first edit", pointer)
                self.assertIn("Before changing files of this pack by any means, including Bash, read the contract: "
                              + os.path.join(PACKS[pack], "rules", "RULES-CONTRACT.md"), pointer)
                self.assertNotIn("# Rules Contract", out)
                self.assertNotIn("<rules-contract", out)

    def test_resolve_still_reads_exactly_one_pack_tag_from_the_pointer_session(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                records = resolve.parse_pack_tags(self.session(pack))
                self.assertEqual([record["name"] for record in records], [pack])

    def test_a_fresh_mark_naming_the_pack_keeps_the_full_contract_at_session_start(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                self.put_mark([pack])
                out = self.session(pack)
                self.assertIn("# Rules Contract", out)
                self.assertNotIn("<asf-pack-pointer", out)

    def test_a_fresh_mark_naming_another_pack_gives_the_pointer(self):
        self.put_mark(["asf-python"])
        out = self.session("asf-dotnet")
        self.assertIn("<asf-pack-pointer", out)
        self.assertNotIn("# Rules Contract", out)

    def test_an_unwritable_state_dir_still_gives_the_pointer_or_the_marked_block(self):
        blocker = os.path.join(self.root, "not-a-dir")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        payload = {"cwd": self.project, "session_id": "s1"}
        self.assertIn("<asf-pack-pointer", self.run_hook("asf-dotnet", "session", payload, state=blocker))
        self.put_mark(["asf-dotnet"])
        self.assertIn("# Rules Contract", self.run_hook("asf-dotnet", "session", payload, state=blocker))

    def test_garbage_stdin_still_gives_the_tag_and_the_pointer(self):
        out = self.run_hook("asf-dotnet", "session", None, raw="garbage")
        self.assertTrue(out.startswith('<asf-pack name="asf-dotnet"'))
        self.assertIn("<asf-pack-pointer", out)


class FirstWrite(PackHookCase):
    def test_first_edit_of_a_cs_file_inserts_the_session_block_once(self):
        expected = self.full_block("asf-dotnet")
        first = self.edit("asf-dotnet", "a.cs")
        self.assertEqual(self.context(first), expected)
        self.assertEqual(self.edit("asf-dotnet", "a.cs"), "")
        self.assertEqual(self.edit("asf-dotnet", "src/B.cs"), "")
        self.assertTrue(os.path.isfile(os.path.join(self.state, "s1", "asf-dotnet.contract")))

    def test_edit_of_a_markdown_file_inserts_nothing(self):
        self.assertEqual(self.edit("asf-dotnet", "README.md"), "")
        self.assertEqual(self.edit("asf-dotnet", os.path.join(self.project, "docs", "a.md")), "")
        self.assertFalse(os.path.exists(os.path.join(self.state, "s1", "asf-dotnet.contract")))

    def test_every_dotnet_source_glob_matches_at_the_top_level_nested_and_as_an_absolute_path(self):
        self.assertEqual(manifest("asf-dotnet")["sourceGlobs"], DOTNET_GLOBS)
        paths = ["a.cs", "src/App/App.csproj", "Pages/Index.razor", "Views/Home.cshtml",
                 os.path.join(self.project, "db", "proc.sql")]
        for index, path in enumerate(paths):
            with self.subTest(path=path):
                self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", path, session_id="s%d" % index)))

    def test_write_and_multiedit_insert_too(self):
        self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs", session_id="w", tool="Write")))
        self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs", session_id="m",
                                                                  tool="MultiEdit")))

    def test_each_pack_inserts_on_its_own_source_file_only(self):
        for pack in SOURCES:
            for other, other_path in SOURCES.items():
                with self.subTest(pack=pack, file=other_path):
                    out = self.edit(pack, other_path, session_id="%s-%s" % (pack, other))
                    if other == pack:
                        self.assertIn("# Rules Contract", self.context(out))
                    else:
                        self.assertEqual(out, "")

    def test_the_entry_skill_inserts_with_or_without_a_leading_slash(self):
        self.assertIn("# Rules Contract", self.context(self.skill("asf-dotnet", "asf-dotnet:dotnet-feature", "k1")))
        self.assertIn("# Rules Contract", self.context(self.skill("asf-dotnet", "/asf-dotnet:dotnet-feature", "k2")))
        self.assertEqual(self.skill("asf-dotnet", "asf-dotnet:dotnet-feature", "k2"), "")
        self.assertEqual(self.skill("asf-dotnet", "asf-python:py-feature", "k3"), "")
        self.assertEqual(self.skill("asf-dotnet", "asf-dotnet:dotnet-code-review", "k3"), "")

    def test_a_subagent_write_inserts_nothing_and_leaves_the_session_marker_unclaimed(self):
        self.assertEqual(self.edit("asf-dotnet", "a.cs", agent_id="agent-1", agent_type="implementer"), "")
        self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs")))

    def test_a_payload_without_a_session_id_inserts_every_time(self):
        for _ in range(2):
            self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs", session_id=None)))

    def test_session_start_resets_the_marker_so_the_contract_returns_after_a_compaction(self):
        self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs")))
        self.session("asf-dotnet")
        self.assertIn("# Rules Contract", self.context(self.edit("asf-dotnet", "a.cs")))

    def test_a_marked_session_start_claims_the_marker_so_the_contract_is_not_inserted_twice(self):
        self.put_mark(["asf-dotnet"])
        self.session("asf-dotnet")
        self.assertEqual(self.edit("asf-dotnet", "a.cs"), "")

    def test_a_session_id_that_is_not_a_plain_name_inserts_nothing(self):
        self.assertEqual(self.edit("asf-dotnet", "a.cs", session_id="../escape"), "")
        self.assertFalse(os.path.exists(os.path.join(self.root, "escape")))

    def test_errors_exit_zero_with_no_output(self):
        blocker = os.path.join(self.root, "not-a-dir")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        self.assertEqual(self.run_hook("asf-dotnet", "pretool", {"cwd": self.project, "session_id": "s1",
                                                                 "tool_name": "Edit",
                                                                 "tool_input": {"file_path": "a.cs"}},
                                       state=blocker), "")
        self.assertEqual(self.run_hook("asf-dotnet", "pretool", None, raw="garbage"), "")
        self.assertEqual(self.run_hook("asf-dotnet", "pretool", {"tool_name": "Edit", "tool_input": "x"}), "")
        self.assertEqual(self.run_hook("asf-dotnet", "pretool", [1, 2]), "")


class FailingStream(io.StringIO):
    """A stdout whose writes fail, like a closed pipe."""

    def write(self, text):
        raise BrokenPipeError("stdout closed")


class PretoolOrder(unittest.TestCase):
    """The marker is checked before the block is built, and a failed insert leaves it unclaimed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.project = os.path.join(self.root, "project")
        os.makedirs(self.project)
        environment = mock.patch.dict(os.environ, {"ASF_STATE_DIR": os.path.join(self.root, "state")})
        environment.start()
        self.addCleanup(environment.stop)
        self.processes = []

        def fake_run(args, **kwargs):
            self.processes.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        runner = mock.patch.object(subprocess, "run", fake_run)
        runner.start()
        self.addCleanup(runner.stop)

    def load(self, pack):
        module = _paths.load_module("inject_pack_order_" + pack.replace("-", "_"),
                                    os.path.join(PACKS[pack], "scripts", "inject-pack.py"))
        self.builds = []
        build = module.build_fields

        def counting_build(payload, mode):
            self.builds.append(mode)
            return build(payload, mode)

        module.build_fields = counting_build
        return module

    def write(self, module, pack, stream=None):
        payload = {"cwd": self.project, "session_id": "s1", "tool_name": "Edit",
                   "tool_input": {"file_path": SOURCES[pack]}}
        out = stream or io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(module.pretool(payload), 0)
        return "" if stream else out.getvalue()

    def marker(self, pack):
        return os.path.join(self.root, "state", "s1", pack + ".contract")

    def test_a_second_matching_write_builds_nothing_runs_no_process_and_prints_nothing(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                module = self.load(pack)
                self.assertIn("# Rules Contract", self.write(module, pack))
                self.builds.clear()
                self.processes.clear()
                self.assertEqual(self.write(module, pack), "")
                self.assertEqual(self.builds, [])
                self.assertEqual(self.processes, [])

    def test_a_failed_print_releases_the_marker_so_the_next_write_inserts(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                module = self.load(pack)
                self.write(module, pack, stream=FailingStream())
                self.assertFalse(os.path.exists(self.marker(pack)))
                self.assertIn("# Rules Contract", self.write(module, pack))
                self.assertTrue(os.path.exists(self.marker(pack)))

    def test_a_failed_build_claims_nothing_so_the_next_write_inserts(self):
        module = self.load("asf-dotnet")
        build = module.build_fields

        def failing_build(payload, mode):
            raise OSError("contract unreadable")

        module.build_fields = failing_build
        self.assertEqual(self.write(module, "asf-dotnet"), "")
        self.assertFalse(os.path.exists(self.marker("asf-dotnet")))
        module.build_fields = build
        self.assertIn("# Rules Contract", self.write(module, "asf-dotnet"))


class Hooks(unittest.TestCase):
    def test_every_pack_runs_pretool_on_writes_and_skills_and_keeps_its_other_hooks(self):
        for pack, root in PACKS.items():
            with self.subTest(pack=pack):
                with open(os.path.join(root, "hooks", "hooks.json"), encoding="utf-8") as handle:
                    hooks = json.load(handle)["hooks"]
                pretool = [group for group in hooks["PreToolUse"]
                           if any(" pretool" in hook["command"] for hook in group["hooks"])]
                self.assertEqual(len(pretool), 1)
                self.assertEqual(pretool[0]["matcher"], "Write|Edit|MultiEdit|Skill")
                self.assertEqual(pretool[0]["hooks"], [{
                    "type": "command",
                    "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/scripts/inject-pack.py\" pretool",
                    "timeout": 10,
                }])
                self.assertIn("PostToolUse", hooks)
                self.assertIn("SessionStart", hooks)
        with open(os.path.join(_paths.DOTNET_ROOT, "hooks", "hooks.json"), encoding="utf-8") as handle:
            dotnet = json.load(handle)["hooks"]
        self.assertIn("context-pack.py", dotnet["PreToolUse"][0]["hooks"][0]["command"])


if __name__ == "__main__":
    unittest.main()
