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
        wake.claim_watcher(state, ORCH, 101, kill=lambda pid, sig: killed.append((pid, sig)), is_watcher=lambda pid: True)
        wake.claim_watcher(state, ORCH, 202, kill=lambda pid, sig: killed.append((pid, sig)), is_watcher=lambda pid: True)
        self.assertEqual(killed, [(101, signal.SIGTERM)])
        wake.claim_watcher(state, ORCH, 303, kill=lambda pid, sig: (_ for _ in ()).throw(ProcessLookupError()),
                           is_watcher=lambda pid: True)
        self.assertEqual((state / f"wake-{ORCH}.pid").read_text(encoding="utf-8"), "303")


    def test_a_claim_waits_for_a_claim_in_progress(self):
        import fcntl
        import threading
        state = self.dir / "state"
        state.mkdir()
        done = threading.Event()
        with open(state / f"wake-{ORCH}.lock", "w", encoding="utf-8") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            worker = threading.Thread(target=lambda: (wake.claim_watcher(state, ORCH, 404, kill=lambda p, s: None,
                                                                         is_watcher=lambda p: False), done.set()))
            worker.start()
            self.assertFalse(done.wait(0.3))
        worker.join(5)
        self.assertTrue(done.is_set())
        self.assertEqual((state / f"wake-{ORCH}.pid").read_text(encoding="utf-8"), "404")


class ReviewFixTest(WatchTest):
    def test_a_hub_error_is_retried_until_the_deadline(self):
        from asf_hub.store import HubError
        real, calls = self.hub.count_personal, []

        def flaky(*a, **kw):
            calls.append(1)
            if len(calls) < 3:
                raise HubError("database is busy, try again")
            return real(*a, **kw)
        self.hub.count_personal = flaky
        self.hub.post("w1", "done", to=ORCH, kind="done")
        self.assertIn("done from w1", self.watch())

    def test_messages_stay_unread_until_the_moment_of_waking(self):
        m = self.hub.post("w1", "finished", to=ORCH, kind="done")
        seen: list[list] = []
        real_sleep = self.sleep

        def sleep(seconds: float) -> None:
            seen.append(self.hub.receipt(m["id"]))
            real_sleep(seconds)
        text = wake.watch(self.hub, ORCH, T0 + timedelta(hours=1), sleep=sleep, clock=self.clock)
        self.assertIn("finished", text)
        self.assertEqual(seen, [[]])
        self.assertEqual([r["session"] for r in self.hub.receipt(m["id"])], [ORCH])

    def test_a_working_session_is_not_woken(self):
        self.hub.join(ORCH, "claude")
        self.hub.set_status(ORCH, "working")
        self.hub.post("w1", "finished", to=ORCH, kind="done")
        self.assertEqual(self.watch(hours=0.01), wake.NO_NEWS)
        self.hub.set_status(ORCH, "idle")
        self.assertIn("finished", self.watch())

    def test_a_pid_that_is_not_a_watcher_is_never_killed(self):
        killed: list[int] = []
        state = self.dir / "state"
        wake.claim_watcher(state, ORCH, 101, kill=lambda pid, sig: killed.append(pid), is_watcher=lambda pid: False)
        wake.claim_watcher(state, ORCH, 202, kill=lambda pid, sig: killed.append(pid), is_watcher=lambda pid: False)
        self.assertEqual(killed, [])

    def test_release_removes_only_its_own_pid_file(self):
        state = self.dir / "state"
        wake.claim_watcher(state, ORCH, 101, kill=lambda pid, sig: None, is_watcher=lambda pid: False)
        wake.release_watcher(state, ORCH, 999)
        self.assertTrue((state / f"wake-{ORCH}.pid").exists())
        wake.release_watcher(state, ORCH, 101)
        self.assertFalse((state / f"wake-{ORCH}.pid").exists())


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
        self.assertFalse((self.hub_dir / "state" / f"wake-{ORCH}.pid").exists())

    def test_script_without_a_hub_exits_0_and_creates_none(self):
        out = self.run_hook(ASF_HUB_SESSION=ORCH, ASF_HUB_WAKE="1")
        self.assertEqual(out.returncode, 0)
        self.assertFalse((self.hub_dir / "hub.db").exists())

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
