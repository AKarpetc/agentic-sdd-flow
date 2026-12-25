"""Session-state hook: Claude Code events become the session's state and status in the hub."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import _paths
from asf_hub.store import Hub

SCRIPT = os.path.join(_paths.CORE_SCRIPTS, "session-state.py")
hook = _paths.load_module("session_state", SCRIPT)


def event(name: str, **extra) -> dict:
    payload = {"hook_event_name": name, "session_id": "abcdef123456", "cwd": "/tmp"}
    payload.update(extra)
    return payload


class TransitionTest(unittest.TestCase):
    def test_prompt_and_tool_use_mean_working(self):
        self.assertEqual(hook.transition(event("UserPromptSubmit")), ("working", None))
        self.assertEqual(hook.transition(event("PostToolUse")), ("working", None))

    def test_permission_prompt_blocks_with_the_notification_text(self):
        got = hook.transition(event("Notification", notification_type="permission_prompt",
                                    message="Claude needs your permission to use Bash"))
        self.assertEqual(got, ("blocked", "asks you: Claude needs your permission to use Bash"))

    def test_questions_and_idle_prompts_mean_waiting_and_only_questions_say_so(self):
        for kind, status in (("idle_prompt", "m"), ("elicitation_dialog", "asks you: m"),
                             ("agent_needs_input", "asks you: m")):
            with self.subTest(kind=kind):
                self.assertEqual(hook.transition(event("Notification", notification_type=kind, message="m")),
                                 ("waiting", status))

    def test_other_notifications_change_nothing(self):
        self.assertIsNone(hook.transition(event("Notification", notification_type="auth_success", message="ok")))

    def test_stop_and_interrupt_mean_idle(self):
        self.assertEqual(hook.transition(event("Stop")), ("idle", None))
        self.assertEqual(hook.transition(event("Interrupt", source="user", reason="stop")), ("idle", None))

    def test_stop_failure_blocks_with_the_error_type(self):
        self.assertEqual(hook.transition(event("StopFailure", error="rate_limit", error_details="429")),
                         ("blocked", "error: rate_limit"))

    def test_session_start_is_idle_and_session_end_is_done(self):
        self.assertEqual(hook.transition(event("SessionStart")), ("idle", None))
        self.assertEqual(hook.transition(event("SessionEnd", reason="other")), ("done", None))

    def test_status_text_is_masked_and_capped(self):
        got = hook.transition(event("Notification", notification_type="permission_prompt",
                                    message="run curl -H token=sk-ant-abcdefghijklmnopqrstuvwxyz0123456789 " + "x" * 400))
        self.assertNotIn("sk-ant-abcdefghijklmnopqrstuvwxyz0123456789", got[1])
        self.assertLessEqual(len(got[1]), hook.MAX_STATUS)


class HookBindingTest(unittest.TestCase):
    def test_the_core_binds_the_hook_to_every_event_it_maps(self):
        hooks_json = os.path.join(_paths.CORE_ROOT, "hooks", "hooks.json")
        with open(hooks_json, encoding="utf-8") as handle:
            hooks = json.load(handle)["hooks"]
        events = set(hook.STATES) | {"Notification", "StopFailure"}
        bound = {name for name, groups in hooks.items()
                 for group in groups for h in group["hooks"] if "session-state.py" in h["command"]}
        self.assertEqual(bound, events)


class HookRunTest(unittest.TestCase):
    def test_an_answered_question_leaves_no_words_behind(self):
        env = {"ASF_HUB_SESSION": "w1"}
        for answered in ("PostToolUse", "UserPromptSubmit", "Stop"):
            with self.subTest(answered=answered):
                self.run_hook(event("Notification", notification_type="permission_prompt", message="May I?"), env)
                self.run_hook(event(answered), env)
                hub = Hub(self.hub_dir / "hub.db")
                self.addCleanup(hub.close)
                self.assertEqual(hub.session("w1")["status"], "")
                hub.set_status("w1", status="on the tests")
                self.run_hook(event("Notification", notification_type="auth_success", message="ok"), env)
                self.assertEqual(hub.session("w1")["status"], "on the tests")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hub_dir = self.root / "hub"
        self.project = self.root / "web-api"
        self.project.mkdir()

    def run_hook(self, payload: dict | None, env: dict | None = None, raw: str | None = None) -> float:
        environ = {k: v for k, v in os.environ.items() if k not in ("ASF_HUB_SESSION", "CLAUDE_PROJECT_DIR")}
        environ.update({"ASF_HUB_DIR": str(self.hub_dir)}, **(env or {}))
        started = time.monotonic()
        proc = subprocess.run([sys.executable, SCRIPT], input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, env=environ, timeout=30)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
        return time.monotonic() - started

    def track_sessions(self) -> None:
        cfg = self.project / ".claude" / "agentic-sdd-flow.json"
        cfg.parent.mkdir()
        cfg.write_text(json.dumps({"orchestration": {"trackSessions": True}}), encoding="utf-8")

    def sessions(self) -> dict:
        if not (self.hub_dir / "hub.db").exists():
            return {}
        hub = Hub(self.hub_dir / "hub.db")
        try:
            return {s["name"]: s for s in hub.sessions()}
        finally:
            hub.close()

    def test_a_session_without_a_hub_name_or_tracking_is_not_recorded(self):
        self.run_hook(event("UserPromptSubmit", cwd=str(self.project)))
        self.assertEqual(self.sessions(), {})

    def test_a_named_worker_is_recorded_under_its_name(self):
        self.run_hook(event("UserPromptSubmit", cwd=str(self.project)), env={"ASF_HUB_SESSION": "proj-1-worker-claude"})
        got = self.sessions()["proj-1-worker-claude"]
        self.assertEqual((got["tool"], got["state"]), ("claude", "working"))

    def set_state(self, name: str, state: str) -> None:
        hub = Hub(self.hub_dir / "hub.db")
        try:
            hub.join(name, "claude")
            hub.set_status(name, state=state, status="from the worker")
        finally:
            hub.close()

    def test_a_named_worker_that_exits_is_not_marked_done_by_the_hook(self):
        self.set_state("w1", "working")
        self.run_hook(event("SessionEnd", cwd=str(self.project), reason="other"),
                      env={"ASF_HUB_SESSION": "w1", "ASF_HUB_WORKER": "1"})
        self.assertEqual(self.sessions()["w1"]["state"], "working")

    def test_a_named_session_that_is_no_worker_is_done_when_it_ends(self):
        self.set_state("orchestrator-acme", "idle")
        self.run_hook(event("SessionEnd", cwd=str(self.project), reason="other"),
                      env={"ASF_HUB_SESSION": "orchestrator-acme"})
        self.assertEqual(self.sessions()["orchestrator-acme"]["state"], "done")

    def test_the_end_of_a_turn_keeps_the_done_a_worker_set(self):
        self.set_state("w1", "done")
        for name in ("PostToolUse", "Stop"):
            self.run_hook(event(name, cwd=str(self.project)), env={"ASF_HUB_SESSION": "w1"})
        self.assertEqual(self.sessions()["w1"]["state"], "done")

    def test_a_new_start_leaves_done(self):
        self.set_state("w1", "done")
        self.run_hook(event("SessionStart", cwd=str(self.project)), env={"ASF_HUB_SESSION": "w1"})
        self.assertEqual(self.sessions()["w1"]["state"], "idle")

    def test_a_new_prompt_soon_after_done_leaves_done(self):
        env = {"ASF_HUB_SESSION": "w1"}
        self.run_hook(event("UserPromptSubmit", cwd=str(self.project)), env=env)
        self.set_state("w1", "done")
        self.run_hook(event("UserPromptSubmit", cwd=str(self.project)), env=env)
        self.assertEqual(self.sessions()["w1"]["state"], "working")

    def test_a_tracked_session_that_ends_is_done(self):
        self.track_sessions()
        self.run_hook(event("SessionEnd", cwd=str(self.project), reason="other"))
        self.assertEqual(self.sessions()["web-api-abcdef-claude"]["state"], "done")

    def test_a_tracked_project_names_the_session_after_its_folder(self):
        self.track_sessions()
        self.run_hook(event("Notification", cwd=str(self.project / "src"), notification_type="permission_prompt",
                            message="Claude needs your permission to use Bash"))
        got = self.sessions()["web-api-abcdef-claude"]
        self.assertEqual((got["project"], got["state"], got["status"]),
                         ("web-api", "blocked", "asks you: Claude needs your permission to use Bash"))

    def test_the_same_state_within_a_minute_is_not_written_again(self):
        env = {"ASF_HUB_SESSION": "w1"}
        self.run_hook(event("PostToolUse"), env=env)
        hub = Hub(self.hub_dir / "hub.db")
        hub.set_status("w1", state="idle")
        hub.close()
        self.run_hook(event("PostToolUse"), env=env)
        self.assertEqual(self.sessions()["w1"]["state"], "idle")

    def test_the_same_state_after_a_minute_is_written_again(self):
        env = {"ASF_HUB_SESSION": "w1"}
        self.run_hook(event("PostToolUse"), env=env)
        hub = Hub(self.hub_dir / "hub.db")
        hub.set_status("w1", state="idle")
        hub.close()
        marker = self.hub_dir / "state" / "abcdef123456"
        mark = json.loads(marker.read_text(encoding="utf-8"))
        marker.write_text(json.dumps({**mark, "at": mark["at"] - 61}), encoding="utf-8")
        self.run_hook(event("PostToolUse"), env=env)
        self.assertEqual(self.sessions()["w1"]["state"], "working")

    def test_a_change_of_state_is_written_at_once(self):
        env = {"ASF_HUB_SESSION": "w1"}
        self.run_hook(event("PostToolUse"), env=env)
        self.run_hook(event("Stop"), env=env)
        self.assertEqual(self.sessions()["w1"]["state"], "idle")

    def test_broken_input_exits_quietly(self):
        self.run_hook(None, env={"ASF_HUB_SESSION": "w1"}, raw="{not json")
        self.assertEqual(self.sessions(), {})

    def test_a_locked_hub_does_not_hold_the_session(self):
        Hub(self.hub_dir / "hub.db").close()
        holder = sqlite3.connect(str(self.hub_dir / "hub.db"), isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN EXCLUSIVE")
        took = self.run_hook(event("Stop"), env={"ASF_HUB_SESSION": "w1"})
        holder.execute("ROLLBACK")
        self.assertLess(took, 5)
        self.assertNotIn("w1", self.sessions())


if __name__ == "__main__":
    unittest.main()
