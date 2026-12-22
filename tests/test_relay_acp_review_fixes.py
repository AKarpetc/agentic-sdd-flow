"""Relay, ACP, delivery and wake review findings: staged secrets in the WIP commit, a stale interrupt in the handoff
turn, a locked hub while a permission waits, a timeout that never ends, a worker that ignores SIGTERM, steer messages
lost to an interrupt, a watcher left deaf to SIGTERM, the successor's branch, a log tail full of subagent lines, and
the project folder of a dispatch."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, cli, deliver, events, relay, store, wake
from asf_hub.store import Hub
from test_hub_permits import add_run
from test_relay_claude import ClaudeRelayCase, worker_script
from test_relay_steps import RelayCase, git

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)


class StagedSecretTest(RelayCase):
    def test_an_env_file_staged_by_the_worker_stays_out_of_the_wip_commit(self):
        link = relay.begin(self.hub, self.wrun)
        (self.repo / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        (self.repo / "work.txt").write_text("w\n", encoding="utf-8")
        git(self.repo, "add", ".env", "work.txt")
        relay.wip_commit(link)
        committed = git(self.repo, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(committed, ["work.txt"])


class HandoffInterruptTest(ClaudeRelayCase):
    def test_the_handoff_turn_starts_with_no_relay_interrupt_waiting(self):
        waiting: list[int] = []
        write = self.handoff_argv(True)

        def argv(run: dict, conversation: str, prompt: str) -> list[str]:
            waiting.append(self.hub.count_personal(run["name"], ("request",), ("interrupt", "resume")))
            return write(run, conversation, prompt)

        self.handoff_calls = []
        relay_orch = self.orch_with(at=0.7)
        from asf_hub import dispatch
        from test_hub_dispatch import FakeSpawner
        dispatch.supervise(self.hub, self.wrun["id"], argv=[sys.executable, "-c", worker_script(900, 0.3)],
                           orch=relay_orch, spawner=FakeSpawner(pid=5151), relay_argv=argv, poll=0.05)
        self.assertEqual(waiting, [0])


class SuccessorBranchTest(RelayCase):
    def test_the_successor_keeps_the_branch_of_the_chain(self):
        self.hub.db.execute("UPDATE runs SET branch = 'feature/ABC-7' WHERE id = ?", (self.wrun["id"],))
        run = dict(self.hub.db.execute("SELECT * FROM runs WHERE id = ?", (self.wrun["id"],)).fetchone())
        link = relay.begin(self.hub, run)
        self.commit("export.py")
        self.handoff(link, "- export")
        out = relay.finish(self.hub, link, self.orch, self.spawner, 0.7)
        self.assertEqual(out["run"]["branch"], "feature/ABC-7")


class SubagentTailTest(unittest.TestCase):
    def test_the_window_is_found_behind_a_long_run_of_subagent_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "run.log"
            main = {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 100}}}
            sub = {"type": "assistant", "parent_tool_use_id": "toolu_1",
                   "message": {"id": "s", "content": [{"type": "text", "text": "x" * 2000}],
                               "usage": {"input_tokens": 900}}}
            lines = [json.dumps(main)] + [json.dumps(sub)] * (events.CONTEXT_TAIL // 2000 + 50)
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertEqual(events.context(log)["used"], 100)


class AcpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Hub(Path(tmp.name) / "hub.db")
        self.addCleanup(self.hub.close)
        self.wrun = add_run(self.hub)
        self.session = acp._Session(self.hub, self.wrun, None, open(os.devnull, "w", encoding="utf-8"), poll=0.01)
        self.addCleanup(self.session.log.close)
        self.session.send = lambda msg: None


class LockedHubPermissionTest(AcpCase):
    def test_a_locked_hub_while_a_permission_waits_does_not_end_the_supervisor(self):
        self.session.inbox.put({"jsonrpc": "2.0", "id": 5, "method": "session/request_permission",
                                "params": {"toolCall": {"title": "git push"}}})
        self.session.inbox.put(None)
        real_get, calls = acp.permits.get, []

        def locked_after_ask(h, perm_id):
            calls.append(perm_id)
            if len(calls) > 1:
                raise sqlite3.OperationalError("database is locked")
            return real_get(h, perm_id)

        with patch.object(acp.permits, "get", side_effect=locked_after_ask), self.assertRaises(acp.AcpError):
            self.session.call("session/prompt", {}, timeout=None)
        self.assertEqual([p["state"] for p in acp.permits.decided(self.hub)], ["gone"])


class CallDeadlineTest(AcpCase):
    def test_a_stream_of_updates_does_not_hold_off_the_timeout(self):
        stop = threading.Event()

        def chatter() -> None:
            until = time.monotonic() + 3
            while not stop.is_set() and time.monotonic() < until:
                self.session.inbox.put({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {}}})
                time.sleep(0.02)

        threading.Thread(target=chatter, daemon=True).start()
        self.addCleanup(stop.set)
        started = time.monotonic()
        with self.assertRaises(acp.AcpError):
            self.session.call("session/prompt", {}, timeout=0.3)
        self.assertLess(time.monotonic() - started, 1.5)


class StubbornAgentTest(unittest.TestCase):
    def test_an_agent_that_ignores_sigterm_is_killed_with_its_group(self):
        code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
        proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        time.sleep(0.3)
        started = time.monotonic()
        with patch.object(acp, "EXIT_TIMEOUT", 0.3):
            acp.stop_agent(proc)
        self.assertIsNotNone(proc.poll())
        self.assertLess(time.monotonic() - started, 5)


class LeftoverProcessTest(unittest.TestCase):
    def test_what_the_agent_started_does_not_outlive_it(self):
        code = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                "print('started', flush=True)")
        proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True, stdout=subprocess.PIPE)
        proc.stdout.readline()
        group = proc.pid
        acp.stop_agent(proc)
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.killpg(group, 0)


class InterruptKeepsSteerTest(unittest.TestCase):
    def test_steer_messages_waiting_with_an_interrupt_reach_the_next_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = Hub(Path(tmp) / "hub.db", clock=lambda: T0)
            try:
                hub.join("owner", "human")
                hub.post("orch", "rename the column too", to="w1", kind="request", mode="steer")
                hub.post("owner", "stop and wait", to="w1", kind="request", mode="interrupt")
                deliver.hook_output("PostToolUse", {"hook_event_name": "PostToolUse"}, hub, "w1")
                resumed = deliver.hook_output("UserPromptSubmit", {"hook_event_name": "UserPromptSubmit"}, hub, "w1")
            finally:
                hub.close()
        self.assertIn("rename the column too", resumed["hookSpecificOutput"]["additionalContext"])


class WatcherSignalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.at = T0
        self.hub = Hub(Path(tmp.name) / "hub.db", clock=lambda: self.at)
        self.addCleanup(self.hub.close)
        self.hub.join("orch", "claude")
        self.hub.set_status("orch", "idle", "")
        self.calls: list[str] = []

    def before_take(self):
        self.calls.append("ignore")
        return lambda: self.calls.append("restore")

    def test_news_taken_by_the_session_meanwhile_wakes_nothing_and_ignores_no_signal(self):
        self.hub.post("w1", "done", to="orch", kind="done")

        def sleep(seconds: float) -> None:
            if seconds == wake.COALESCE:
                self.hub.take_personal("orch", wake.WAKE_KINDS)
            self.at += timedelta(seconds=seconds)

        text = wake.watch(self.hub, "orch", T0 + timedelta(minutes=1), sleep=sleep, clock=lambda: self.at,
                          before_take=self.before_take)
        self.assertEqual(text, wake.NO_NEWS)
        self.assertEqual(self.calls, [])

    def test_a_failing_take_restores_the_signal(self):
        self.hub.post("w1", "done", to="orch", kind="done")
        real, fail = wake.deliver.take, [True]

        def take(h, name, kinds):
            if fail and fail.pop():
                raise store.HubBusy("busy")
            return real(h, name, kinds)

        with patch.object(wake.deliver, "take", side_effect=take):
            text = wake.watch(self.hub, "orch", T0 + timedelta(minutes=5), sleep=lambda s: None,
                              clock=lambda: self.at, before_take=self.before_take)
        self.assertIn("done", text)
        self.assertEqual(self.calls, ["ignore", "restore", "ignore"])

    def test_an_empty_take_restores_the_signal(self):
        self.hub.post("w1", "done", to="orch", kind="done")
        real, empty = wake.deliver.take, [True]

        def take(h, name, kinds):
            if empty and empty.pop():
                return None
            return real(h, name, kinds)

        with patch.object(wake.deliver, "take", side_effect=take):
            text = wake.watch(self.hub, "orch", T0 + timedelta(minutes=5), sleep=lambda s: None,
                              clock=lambda: self.at, before_take=self.before_take)
        self.assertIn("done", text)
        self.assertEqual(self.calls, ["ignore", "restore", "ignore"])


class ProjectDirTest(unittest.TestCase):
    def test_dispatch_takes_the_project_from_project_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            repo, root, elsewhere = base / "acme", base / "root", base / "else"
            for d in (repo, root / ".claude", elsewhere):
                d.mkdir(parents=True)
            git(repo, "init", "-q")
            (root / ".claude" / "agentic-sdd-flow.json").write_text('{"orchestration": {}}', encoding="utf-8")
            brief = root / "brief.md"
            brief.write_text("# ABC-1\n", encoding="utf-8")
            out = io.StringIO()
            env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "ASF_HUB_SESSION")}
            env["ASF_HUB_DIR"] = str(base / "hub")
            with patch.dict(os.environ, env, clear=True), redirect_stdout(out), redirect_stderr(io.StringIO()):
                cwd = os.getcwd()
                os.chdir(elsewhere)
                try:
                    code = cli.main(["dispatch", "--as", "acme-orch-claude", "--tool", "claude", "--key", "ABC-1",
                                     "--brief", str(brief), "--repo", str(repo), "--project-dir", str(root),
                                     "--dry-run", "--json"])
                finally:
                    os.chdir(cwd)
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out.getvalue())["plan"]["report"].startswith(str(root)))


if __name__ == "__main__":
    unittest.main()
