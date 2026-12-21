"""SessionStart hook that puts a worker CLI installed off PATH (agy in ~/.gemini/bin) on the session's PATH."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths

SCRIPT = Path(_paths.CORE_SCRIPTS) / "tool-path.py"
HOOKS = Path(_paths.CORE_ROOT) / "hooks" / "hooks.json"


class ToolPathHookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env_file = self.home / "session.env"
        self.env_file.write_text("", encoding="utf-8")
        self.agy_dir = self.home / ".gemini" / "bin"

    def install_agy(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        agy = directory / "agy"
        agy.write_text("#!/bin/sh\n", encoding="utf-8")
        agy.chmod(0o755)

    def run_hook(self, path: str = "/usr/bin:/bin", env_file: bool = True) -> subprocess.CompletedProcess:
        env = {"HOME": str(self.home), "PATH": path}
        if env_file:
            env["CLAUDE_ENV_FILE"] = str(self.env_file)
        return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps({"hook_event_name": "SessionStart"}),
                              capture_output=True, text=True, env=env, timeout=10)

    def test_agy_in_the_antigravity_home_goes_on_the_session_path(self):
        self.install_agy(self.agy_dir)
        out = self.run_hook()
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")
        self.assertEqual(self.env_file.read_text(encoding="utf-8").count("export PATH="), 1)
        found = subprocess.run(["/bin/sh", "-c", f". {self.env_file}; command -v agy"], capture_output=True,
                               text=True, env={"PATH": "/usr/bin:/bin"}, timeout=10)
        self.assertEqual(found.stdout.strip(), str(self.agy_dir / "agy"))

    def test_a_home_path_with_shell_characters_stays_one_literal_folder(self):
        self.home = self.home / 'it\'s "$HOME" `x`'
        self.agy_dir = self.home / ".gemini" / "bin"
        self.install_agy(self.agy_dir)
        self.run_hook()
        found = subprocess.run(["/bin/sh", "-c", f". '{self.env_file}'; command -v agy"], capture_output=True,
                               text=True, env={"PATH": "/usr/bin:/bin"}, timeout=10)
        self.assertEqual(found.stdout.strip(), str(self.agy_dir / "agy"))

    def test_a_second_start_of_the_session_does_not_add_it_twice(self):
        self.install_agy(self.agy_dir)
        self.run_hook()
        self.run_hook()
        self.assertEqual(self.env_file.read_text(encoding="utf-8").count("export PATH"), 1)

    def test_agy_already_on_path_changes_nothing(self):
        self.install_agy(self.agy_dir)
        other = self.home / "bin"
        self.install_agy(other)
        self.run_hook(path=f"{other}:/usr/bin:/bin")
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), "")

    def test_no_agy_anywhere_changes_nothing(self):
        out = self.run_hook()
        self.assertEqual(out.returncode, 0)
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), "")

    def test_without_an_env_file_the_hook_exits_quietly(self):
        self.install_agy(self.agy_dir)
        out = self.run_hook(env_file=False)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_the_hook_runs_on_every_session_start(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
        commands = [h["command"] for group in hooks if not group.get("matcher") for h in group["hooks"]]
        self.assertTrue(any("tool-path.py" in c for c in commands))


if __name__ == "__main__":
    unittest.main()
