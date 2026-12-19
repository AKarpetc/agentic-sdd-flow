"""SubagentStart scope of the four language packs: a fresh active-pack mark limits the contracts to its packs."""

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
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def stamp(age):
    return (datetime.now(timezone.utc) - age).strftime(TIME_FORMAT)


class SubagentScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.project = os.path.join(self.root, "project")
        os.makedirs(self.project)

    def put_mark(self, packs, age=timedelta(minutes=5), directory=None, raw=None):
        path = os.path.join(directory or self.project, ".superpowers", "sdd", "active-pack.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if raw is None:
            raw = json.dumps({"runId": "run-1", "packs": packs, "files": [],
                              "startedAt": stamp(age), "updatedAt": stamp(age)})
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(raw)

    def run_pack(self, pack, payload=None, project_env=None):
        script = os.path.join(PACKS[pack], "scripts", "inject-pack.py")
        payload = {"cwd": self.project} if payload is None else payload
        env = _paths.hook_env(GIT_CEILING_DIRECTORIES=self.root, PATH="/usr/bin:/bin")
        if project_env:
            env["CLAUDE_PROJECT_DIR"] = project_env
        proc = subprocess.run([sys.executable, script, "subagent"], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, cwd=self.root, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        return proc.stdout

    def speaking(self, payload=None, project_env=None):
        return {pack for pack in PACKS if self.run_pack(pack, payload, project_env)}

    def test_mark_naming_dotnet_inserts_only_the_dotnet_contract(self):
        self.put_mark(["asf-dotnet"])
        self.assertEqual(self.speaking(), {"asf-dotnet"})
        context = json.loads(self.run_pack("asf-dotnet"))["hookSpecificOutput"]["additionalContext"]
        self.assertIn('<asf-pack name="asf-dotnet"', context)
        self.assertIn("<rules-contract", context)

    def test_mark_naming_python_and_typescript_inserts_both(self):
        self.put_mark(["asf-python", "asf-typescript"])
        self.assertEqual(self.speaking(), {"asf-python", "asf-typescript"})

    def test_no_mark_inserts_all_four(self):
        self.assertEqual(self.speaking(), set(PACKS))

    def test_stale_mark_inserts_all_four(self):
        self.put_mark(["asf-dotnet"], age=timedelta(hours=7))
        self.assertEqual(self.speaking(), set(PACKS))

    def test_corrupt_mark_inserts_all_four(self):
        self.put_mark([], raw='{"runId": "run-1", "packs": ["asf-dot')
        self.assertEqual(self.speaking(), set(PACKS))

    def test_payload_cwd_wins_over_the_project_env(self):
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self.put_mark(["asf-swift"], directory=other)
        self.assertEqual(self.speaking({"cwd": other}, project_env=self.project), {"asf-swift"})

    def test_project_env_is_used_without_a_payload_cwd(self):
        self.put_mark(["asf-python"])
        self.assertEqual(self.speaking({}, project_env=self.project), {"asf-python"})

    def test_a_mark_naming_no_pack_inserts_all_four(self):
        self.put_mark([])
        self.assertEqual(self.speaking(), set(PACKS))

    def test_a_mark_dated_hours_ahead_inserts_all_four(self):
        self.put_mark(["asf-dotnet"], age=timedelta(hours=-2))
        self.assertEqual(self.speaking(), set(PACKS))

    def test_dotnet_skips_the_navigator_probe_for_another_packs_run(self):
        self.put_mark(["asf-python"])
        module = _paths.load_module("dotnet_inject_scope", os.path.join(_paths.DOTNET_SCRIPTS, "inject-pack.py"))
        probe = mock.Mock(return_value="")
        stdin, stdout = io.StringIO(json.dumps({"cwd": self.project})), io.StringIO()
        with mock.patch.object(module, "navigator_note", probe), mock.patch.object(sys, "stdin", stdin), \
                mock.patch.object(sys, "argv", ["inject-pack.py", "subagent"]), \
                mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": self.root}), \
                contextlib.redirect_stdout(stdout):
            self.assertEqual(module.main(), 0)
        self.assertEqual(stdout.getvalue(), "")
        probe.assert_not_called()

    def test_named_pack_keeps_the_read_only_pointer(self):
        self.put_mark(["asf-python"])
        out = self.run_pack("asf-python", {"cwd": self.project, "agent_type": "agentic-sdd-flow:findings-verifier"})
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('<asf-pack name="asf-python"', context)
        self.assertNotIn("# Rules Contract", context)
        self.assertIn("RULES-CONTRACT.md", context)


if __name__ == "__main__":
    unittest.main()
