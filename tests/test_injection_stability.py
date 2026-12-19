"""Every hook insertion is byte-identical between two agents of one run that share the same inputs."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _paths
import active_pack

CORE_HOOK = os.path.join(_paths.CORE_SCRIPTS, "inject-rules.py")
PACKS = {
    "asf-dotnet": (_paths.DOTNET_ROOT, "src/App/Program.cs"),
    "asf-typescript": (_paths.TS_ROOT, "web/index.ts"),
    "asf-python": (_paths.PY_ROOT, "src/app.py"),
    "asf-swift": (_paths.SWIFT_ROOT, "ios/App/App.swift"),
}
PROJECT_FILES = {
    "package.json": "{}\n",
    "pyproject.toml": "[project]\nname = \"app\"\n",
    "Package.swift": "// swift-tools-version:5.9\n",
    "project.yml": "name: App\n",
    ".swiftlint.yml": "disabled_rules: []\n",
    "App.csproj": "<Project Sdk=\"Microsoft.NET.Sdk\"/>\n",
    "docs/OVERLAY.md": "# Overlay\n\nThe billing service owns invoices.\n",
    ".claude/rules/TEAM.md": "Team rule.\n",
    "web/CONTRACT.md": "Web contract.\n",
}
CONFIG = {
    "overlayContract": "docs/OVERLAY.md",
    "routing": {"default": "quick", "maxAutoTier": "mix"},
    "extensions": {
        "extraReviewers": ["team-reviewer"],
        "testing": "acceptance-testing",
        "contracts": [".claude/rules/TEAM.md", {"path": "web/CONTRACT.md", "paths": ["web/**"]}],
    },
}
PROMPT = "Execute the plan with subagent-driven-development."
CALL_GAP_SECONDS = 1.1


def per_call(index):
    """The fields that differ between two agents (or two sessions) of one run."""
    return {"session_id": "session-%d" % index, "transcript_path": "/transcripts/session-%d.jsonl" % index,
            "agent_id": "agent-%d" % index, "agent_transcript_path": "/transcripts/agent-%d.jsonl" % index}


def cases(project):
    """(name, script, mode, payload builder) for every hook script and mode."""
    found = []

    def subagent(agent_type):
        return lambda call: dict(call, cwd=project, hook_event_name="SubagentStart", agent_type=agent_type)

    def session(call):
        return {"cwd": project, "hook_event_name": "SessionStart", "source": "startup",
                "session_id": call["session_id"], "transcript_path": call["transcript_path"]}

    def prompt(call):
        return {"cwd": project, "hook_event_name": "UserPromptSubmit", "prompt": PROMPT,
                "session_id": call["session_id"], "transcript_path": call["transcript_path"]}

    hooks = [("agentic-sdd-flow", CORE_HOOK, None)]
    hooks += [(pack, os.path.join(root, "scripts", "inject-pack.py"), source)
              for pack, (root, source) in PACKS.items()]
    for name, script, source in hooks:
        found.append((name + " session", script, "session", session))
        found.append((name + " subagent", script, "subagent", subagent("general-purpose")))
        found.append((name + " subagent pointer", script, "subagent",
                      subagent("agentic-sdd-flow:findings-verifier")))
        found.append((name + " prompt", script, "prompt", prompt))
        if source is None:
            continue

        def pretool(call, source=source):
            return {"cwd": project, "hook_event_name": "PreToolUse", "tool_name": "Write",
                    "tool_input": {"file_path": os.path.join(project, source), "content": "x"},
                    "session_id": call["session_id"] + "-writer", "transcript_path": call["transcript_path"]}

        found.append((name + " pretool", script, "pretool", pretool))
    return found


class InsertionStability(unittest.TestCase):
    """Each hook runs twice per scenario, a second apart, with only the per-agent fields changed."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = os.path.realpath(tmp.name)
        cls.state = os.path.join(cls.root, "state")
        cls.cache = os.path.join(cls.root, "cache")
        cls.outputs = {}
        for scenario in ("unmarked", "marked"):
            project = os.path.join(cls.root, scenario)
            for rel, content in PROJECT_FILES.items():
                path = os.path.join(project, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
            with open(os.path.join(project, ".claude", "agentic-sdd-flow.json"), "w", encoding="utf-8") as handle:
                json.dump(CONFIG, handle)
        cls.write_mark()
        for index in (1, 2):
            if index == 2:
                time.sleep(CALL_GAP_SECONDS)
            for scenario in ("unmarked", "marked"):
                project = os.path.join(cls.root, scenario)
                for name, script, mode, build in cases(project):
                    proc = cls.run_hook(script, mode, build(per_call(index)), project)
                    cls.outputs.setdefault((scenario, name), []).append(proc)

    @classmethod
    def write_mark(cls):
        project = os.path.join(cls.root, "marked")
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": cls.root}):
            active_pack.write(project, "run-1", sorted(PACKS), [source for _, source in PACKS.values()])

    @classmethod
    def run_hook(cls, script, mode, payload, project):
        state = os.path.join(cls.state, os.path.basename(project))
        env = _paths.hook_env(GIT_CEILING_DIRECTORIES=cls.root, PATH="/usr/bin:/bin", ASF_STATE_DIR=state,
                              ASF_TS_CACHE_DIR=cls.cache, ASF_TS_NO_INSTALL="1", CLAUDE_PROJECT_DIR=project)
        return subprocess.run([sys.executable, script, mode], input=json.dumps(payload), capture_output=True,
                              text=True, env=env, cwd=cls.root, timeout=60)

    def assert_stable(self, prefix):
        names = [key for key in self.outputs if key[1].split(" ")[0] == prefix]
        self.assertTrue(names, prefix)
        for key in names:
            with self.subTest(scenario=key[0], case=key[1]):
                first, second = self.outputs[key]
                for proc in (first, second):
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(proc.stderr, "")
                self.assertTrue(first.stdout.strip(), "the hook inserted nothing, so the comparison proves nothing")
                self.assertEqual(first.stdout, second.stdout)

    def test_core_rules_hook_is_stable_in_every_mode(self):
        self.assert_stable("agentic-sdd-flow")

    def test_dotnet_pack_hook_is_stable_in_every_mode(self):
        self.assert_stable("asf-dotnet")

    def test_typescript_pack_hook_is_stable_in_every_mode(self):
        self.assert_stable("asf-typescript")

    def test_python_pack_hook_is_stable_in_every_mode(self):
        self.assert_stable("asf-python")

    def test_swift_pack_hook_is_stable_in_every_mode(self):
        self.assert_stable("asf-swift")

    def test_marked_scenario_reaches_the_full_contract(self):
        for pack in PACKS:
            with self.subTest(pack=pack):
                unmarked = self.outputs[("unmarked", pack + " session")][0].stdout
                marked = self.outputs[("marked", pack + " session")][0].stdout
                self.assertIn("<asf-pack-pointer", unmarked)
                self.assertNotIn("<asf-pack-pointer", marked)
                self.assertIn("<rules-contract", marked)


if __name__ == "__main__":
    unittest.main()
