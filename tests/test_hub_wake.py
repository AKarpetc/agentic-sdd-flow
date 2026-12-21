"""The orchestrator's wake watcher: waits on the hub without a model and wakes the idle session on news."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _paths
from asf_hub import deliver, wake
from asf_hub.store import Hub

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
SCRIPT = Path(_paths.CORE_SCRIPTS) / "hub-wake.py"
HOOKS = Path(_paths.CORE_ROOT) / "hooks" / "hooks.json"
ORCH = "orchestrator-acme"


class Clock:
    def __init__(self):
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = Clock()
        self.hub = Hub(self.dir / "hub.db", clock=self.clock)
        self.addCleanup(self.hub.close)
        self.slept: list[float] = []
        self.arrivals: dict[int, tuple] = {}

    def sleep(self, seconds: float) -> None:
        """Advances the fake clock; a message scheduled for this sleep arrives during it."""
        self.slept.append(seconds)
        self.clock.at += timedelta(seconds=seconds)
        post = self.arrivals.pop(len(self.slept), None)
        if post:
            self.hub.post(*post[0], **post[1])

    def watch(self, hours: float = 1) -> str:
        return wake.watch(self.hub, ORCH, T0 + timedelta(hours=hours), sleep=self.sleep, clock=self.clock)

    def test_wakes_on_a_personal_question(self):
        self.arrivals[3] = (("w1", "may I push?"), {"to": ORCH, "kind": "question"})
        text = self.watch()
        self.assertTrue(text.startswith(deliver.HEADER))
        self.assertIn("question from w1: may I push?", text)

    def test_update_and_broadcast_and_own_messages_do_not_wake(self):
        self.hub.post("w1", "step 2 of 5", to=ORCH, kind="update")
        self.hub.post("w2", "deploy window opens", to="all", kind="alert")
        self.hub.post(ORCH, "note to self", to=ORCH, kind="request")
        self.assertEqual(self.watch(hours=0.01), wake.NO_NEWS)

    def test_messages_arriving_within_two_seconds_are_joined(self):
        self.hub.post("w1", "done with ABC-1", to=ORCH, kind="done")
        self.arrivals[1] = (("w2", "done with ABC-2"), {"to": ORCH, "kind": "done"})
        text = self.watch()
        self.assertIn("done with ABC-1", text)
        self.assertIn("done with ABC-2", text)
        self.assertEqual(self.slept, [wake.COALESCE])

    def test_deadline_returns_the_no_news_line(self):
        self.assertEqual(self.watch(hours=0.01), wake.NO_NEWS)
        self.assertTrue(all(s == wake.INTERVAL for s in self.slept))

    def test_a_new_watcher_stops_the_previous_one(self):
        killed: list[tuple[int, int]] = []
        state = self.dir / "state"
        wake.claim_watcher(state, ORCH, 101, kill=lambda pid, sig: killed.append((pid, sig)))
        wake.claim_watcher(state, ORCH, 202, kill=lambda pid, sig: killed.append((pid, sig)))
        self.assertEqual(killed, [(101, signal.SIGTERM)])
        wake.claim_watcher(state, ORCH, 303, kill=lambda pid, sig: (_ for _ in ()).throw(ProcessLookupError()))
        self.assertEqual((state / f"wake-{ORCH}.pid").read_text(encoding="utf-8"), "303")


class ScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub_dir = Path(tmp.name) / "hub"

    def run_hook(self, **env_extra: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("ASF_HUB_SESSION", "ASF_HUB_WAKE")}
        env.update({"ASF_HUB_DIR": str(self.hub_dir), **env_extra})
        return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps({"hook_event_name": "Stop"}),
                              capture_output=True, text=True, env=env, timeout=60)

    def test_script_without_wake_env_exits_0_at_once(self):
        out = self.run_hook(ASF_HUB_SESSION=ORCH)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        self.assertFalse(self.hub_dir.exists())

    def test_script_wakes_with_exit_2_and_text_on_stderr(self):
        h = Hub(self.hub_dir / "hub.db")
        h.post("w1", "finished ABC-1", to=ORCH, kind="done")
        h.close()
        out = self.run_hook(ASF_HUB_SESSION=ORCH, ASF_HUB_WAKE="1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("done from w1: finished ABC-1", out.stderr)
        self.assertTrue((self.hub_dir / "state" / f"wake-{ORCH}.pid").is_file())

    def test_script_on_a_newer_schema_exits_0(self):
        h = Hub(self.hub_dir / "hub.db")
        h.db.execute("UPDATE meta SET value = '99' WHERE key = 'schema_version'")
        h.close()
        out = self.run_hook(ASF_HUB_SESSION=ORCH, ASF_HUB_WAKE="1")
        self.assertEqual(out.returncode, 0)

    def test_hooks_json_binds_stop_with_async_rewake(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        [entry] = [h for group in hooks["Stop"] for h in group["hooks"] if "hub-wake.py" in h["command"]]
        self.assertIs(entry["asyncRewake"], True)
        self.assertEqual(entry["timeout"], wake.TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
