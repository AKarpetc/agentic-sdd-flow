"""Memory hooks: the repository block at session start, consolidation after a session or a worker run."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
import test_hub_dispatch
from asf_hub import consolidate, memory

CONTEXT = Path(_paths.CORE_SCRIPTS) / "memory-context.py"
END = Path(_paths.CORE_SCRIPTS) / "memory-end.py"
HOOKS = Path(_paths.CORE_ROOT) / "hooks" / "hooks.json"


def git(cwd: Path, *argv: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *argv], check=True, capture_output=True, timeout=10)


class HookCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.mem_dir = self.tmp / "mem"
        self.repo = self.tmp / "acme-api"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-q", "--allow-empty",
            "-m", "root")
        env = patch.dict(os.environ, {"ASF_MEMORY_DIR": str(self.mem_dir)})
        env.start()
        self.addCleanup(env.stop)
        for key in ("ASF_MEMORY_CONSOLIDATING", "ASF_MEMORY_REPO"):
            os.environ.pop(key, None)

    def hook(self, script: Path, event: str, **env: str) -> subprocess.CompletedProcess:
        full = {k: v for k, v in os.environ.items() if k not in ("ASF_MEMORY_CONSOLIDATING", "ASF_MEMORY_REPO")}
        full.update({"ASF_MEMORY_DIR": str(self.mem_dir), **env})
        return subprocess.run([sys.executable, str(script)], input=json.dumps({"hook_event_name": event,
                                                                               "cwd": str(self.repo)}),
                              capture_output=True, text=True, env=full, cwd=str(self.repo), timeout=30)

    def owner_fact(self, text: str = "Server builds with .NET 11 SDK") -> None:
        mem = memory.Memory()
        mem.add_owner(text, memory.scope_for(str(self.repo)))
        mem.close()


class ContextHookTest(HookCase):
    def test_session_start_injects_the_repository_block(self):
        self.owner_fact()
        out = self.hook(CONTEXT, "SessionStart")
        self.assertEqual(out.returncode, 0)
        block = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(block["hookEventName"], "SessionStart")
        self.assertTrue(block["additionalContext"].startswith('<memory source="asf-hub" repo="acme-api">'))
        self.assertIn("Server builds with .NET 11 SDK (owner, ", block["additionalContext"])

    def test_session_start_prints_nothing_without_a_database_and_creates_none(self):
        out = self.hook(CONTEXT, "SessionStart")
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertFalse((self.mem_dir / "memory.db").exists())

    def test_hooks_do_nothing_while_consolidating(self):
        self.owner_fact()
        for script, event in ((CONTEXT, "SessionStart"), (END, "SessionEnd")):
            with self.subTest(script=script.name):
                out = self.hook(script, event, ASF_MEMORY_CONSOLIDATING="1")
                self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_session_end_without_a_database_exits_quietly(self):
        out = self.hook(END, "SessionEnd")
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertFalse((self.mem_dir / "memory.db").exists())

    def test_hooks_json_binds_both_scripts(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        start = [h["command"] for g in hooks["SessionStart"] if not g.get("matcher") for h in g["hooks"]]
        end = [h["command"] for g in hooks["SessionEnd"] for h in g["hooks"]]
        self.assertTrue(any("memory-context.py" in c for c in start))
        self.assertTrue(any("memory-end.py" in c for c in end))


class SpawnTest(HookCase):
    def test_session_end_spawns_only_with_pending_candidates(self):
        with patch.object(consolidate, "spawn_background") as spawn:
            self.assertFalse(consolidate.spawn_if_pending())
            self.owner_fact()
            self.assertFalse(consolidate.spawn_if_pending())
            mem = memory.Memory()
            mem.propose("Tests need Docker", "semantic", "ran", memory.scope_for(str(self.repo)))
            mem.close()
            self.assertTrue(consolidate.spawn_if_pending())
            with patch.dict(os.environ, {"ASF_MEMORY_CONSOLIDATING": "1"}):
                self.assertFalse(consolidate.spawn_if_pending())
        spawn.assert_called_once()


class WorkerRunTest(test_hub_dispatch.Base):
    def test_a_finished_run_spawns_consolidation(self):
        run = test_hub_dispatch.SuperviseTest.start(self, "print('working')")
        with patch.object(consolidate, "spawn_if_pending") as spawn:
            dispatch_code = test_hub_dispatch.dispatch.supervise(self.hub, run["id"])
        self.assertEqual(dispatch_code, 0)
        spawn.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
