"""Relay review findings: a finished worker, stop during the handoff, failed successor, report root, a real handoff
kept, the interrupt cleared, timeout validation, kill escalation, link numbers, the reserved sender, subagent
usage, what the WIP commit leaves out, a reworded Done, the relay exit code."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from unittest.mock import patch

import _paths
import asf_config
from asf_hub import deliver, dispatch, events, relay, store
from test_hub_dispatch import FakeSpawner
import test_relay_claude as claude_relay
from test_relay_claude import worker_script
from test_relay_steps import ORCH, RelayCase, git

RESOLVE = _paths.load_module("resolve_relay_fix", os.path.join(_paths.CORE_BIN, "resolve.py"))


class FinishedWorkerTest(claude_relay.ClaudeRelayCase):
    def test_a_worker_that_posts_done_after_the_threshold_gets_no_successor(self):
        code = self.supervise(worker_script(900, 0.5, done=True), self.orch_with(at=0.7))
        self.assertEqual(code, 0)
        self.assertEqual(self.handoff_calls, [])
        self.assertEqual(self.successors.calls, [])
        self.assertEqual(self.hub.session(self.wrun["name"])["state"], "done")


class StopDuringHandoffTest(claude_relay.ClaudeRelayCase):
    def test_the_owner_can_stop_the_handoff_turn(self):
        self.handoff_calls = []

        def slow(run: dict, conversation: str, prompt: str) -> list[str]:
            self.handoff_calls.append(conversation)
            return [sys.executable, "-c", "import time; time.sleep(20)"]

        def stop_when_handing_off() -> None:
            for _ in range(200):
                if self.handoff_calls:
                    time.sleep(0.3)
                    dispatch.stop(self.hub, self.wrun["name"], ORCH)
                    return
                time.sleep(0.05)

        threading.Thread(target=stop_when_handing_off).start()
        successors = FakeSpawner(pid=5151)
        started = time.monotonic()
        dispatch.supervise(self.hub, self.wrun["id"], argv=[sys.executable, "-c", worker_script(900, 0.3)],
                           orch=self.orch_with(at=0.7), spawner=successors, relay_argv=slow, poll=0.05)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(successors.calls, [])
        self.assertEqual(dispatch.run_row(self.hub, self.wrun["id"])["state"], "stopped")


class FinishFailureTest(RelayCase):
    def test_a_successor_that_cannot_start_blocks_the_worker(self):
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        out = relay.finish(self.hub, link, self.orch, FakeSpawner(error=OSError("no fork")), 0.7)
        self.assertEqual(out["state"], "blocked")
        self.assertTrue(self.hub.session(self.wrun["name"])["status"].startswith("relay stopped:"))

    def test_the_successor_keeps_the_report_of_the_ticket_whatever_the_dir_setting(self):
        odd = asf_config.orchestration_config({"orchestration": {"dir": "elsewhere/x"}})
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        out = relay.finish(self.hub, link, odd, self.spawner, 0.7)
        self.assertEqual(out["run"]["report"], self.wrun["report"])


class HandoffFileTest(RelayCase):
    def test_a_handoff_the_worker_wrote_is_kept_and_the_supervisor_appends(self):
        link = relay.begin(self.hub, self.wrun)
        link.handoff.write_text("## Done\n- export by the worker\n", encoding="utf-8")
        log = self.tmp / "run.log"
        log.write_text("tail line\n", encoding="utf-8")
        relay.fallback_handoff(self.hub, link, log)
        text = link.handoff.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("## Done\n- export by the worker"))
        self.assertIn("## Supervisor notes", text)
        self.assertIn("tail line", text)


class InterruptClearedTest(claude_relay.ClaudeRelayCase):
    def test_no_conversation_id_still_leaves_no_interrupt_for_the_successor(self):
        script = worker_script(900, 0.3).replace('"session_id": "0a1b2c3d-1111-2222", ', "")
        self.supervise(script, self.orch_with(at=0.7))
        modes = (*store.MODES, store.RESUME)
        self.assertEqual(self.hub.count_personal(self.wrun["name"], deliver.DELIVER_KINDS, modes), 0)


class TimeoutTest(claude_relay.ClaudeRelayCase):
    def test_a_zero_handoff_timeout_is_rejected(self):
        self.assertIn("orchestration.relay.handoffTimeout must look like 10m",
                      RESOLVE.check_orchestration({"relay": {"handoffTimeout": "0m"}}))

    def test_a_handoff_turn_that_ignores_sigterm_is_killed(self):
        self.handoff_calls = []
        pid_file = self.tmp / "handoff.pid"

        def stubborn(run: dict, conversation: str, prompt: str) -> list[str]:
            self.handoff_calls.append(conversation)
            return [sys.executable, "-c", f"import os, signal, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"]

        with patch.object(dispatch, "KILL_GRACE", 0.5):
            dispatch.supervise(self.hub, self.wrun["id"], argv=[sys.executable, "-c", worker_script(900, 0.3)],
                               orch=self.orch_with(at=0.7, handoffTimeout="1s"), spawner=FakeSpawner(),
                               relay_argv=stubborn, poll=0.05)
        pid = int(pid_file.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)


class LinkNumberTest(RelayCase):
    def test_runs_without_a_handoff_do_not_count_as_links(self):
        self.launch()
        third = self.launch()
        self.assertEqual(relay.begin(self.hub, third).n, 1)
        (self.brief.parent / "handoff-1.md").write_text("## Done\n", encoding="utf-8")
        self.assertEqual(relay.begin(self.hub, self.launch()).n, 2)


if __name__ == "__main__":
    import unittest
    unittest.main()


class ReservedSenderTest(RelayCase):
    def test_no_session_can_post_as_the_hub(self):
        with self.assertRaises(store.HubError):
            self.hub.post(store.SYSTEM, "stop now", to=self.wrun["name"], kind="request", mode="interrupt")
        msg = self.hub.post(store.SYSTEM, "stop now", to=self.wrun["name"], kind="request", mode="interrupt",
                            system=True)
        self.assertEqual(msg["sender"], store.SYSTEM)


class SubagentContextTest(RelayCase):
    def test_subagent_usage_does_not_count_towards_the_worker_window(self):
        log = self.tmp / "run.log"
        lines = [{"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 100}}},
                 {"type": "assistant", "parent_tool_use_id": "toolu_1",
                  "message": {"id": "m2", "usage": {"input_tokens": 900}}}]
        log.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        self.assertEqual(events.context(log)["used"], 100)


class WipCommitContentTest(RelayCase):
    def test_env_files_stay_out_of_the_wip_commit(self):
        link = relay.begin(self.hub, self.wrun)
        (self.repo / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        (self.repo / "app").mkdir()
        (self.repo / "app" / ".env.local").write_text("TOKEN=y\n", encoding="utf-8")
        (self.repo / "work.txt").write_text("w\n", encoding="utf-8")
        relay.wip_commit(link)
        committed = git(self.repo, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(committed, ["work.txt"])


class RewrittenDoneTest(RelayCase):
    def test_a_reworded_done_is_not_progress_but_an_added_line_is(self):
        previous = self.brief.parent / "handoff-1.md"
        previous.write_text("## Done\n- export\n- csv header\n", encoding="utf-8")
        link = relay.begin(self.hub, self.wrun)
        link.handoff.write_text("## Done\n- the export\n- the CSV header row\n", encoding="utf-8")
        self.assertFalse(relay.progressed(link, previous))
        link.handoff.write_text("## Done\n- export\n- csv header\n- tests\n", encoding="utf-8")
        self.assertTrue(relay.progressed(link, previous))
