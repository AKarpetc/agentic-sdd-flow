"""The supervisor's ACP client against a scripted agent: session setup, events, usage and permission requests."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, permits
from asf_hub.store import Hub

AGENT = Path(__file__).resolve().parent / "fixtures" / "fake_acp_agent.py"
T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
WORKER, ORCH = "acme-abc-1-antigravity", "orchestrator-acme"


class Clock:
    def __init__(self):
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


class SplitArgvTest(unittest.TestCase):
    def test_pulls_model_conversation_and_prompt_out_of_the_launch(self):
        got = acp.split_argv(["agy", "acp", "--add-dir", "/g", "--model", "gemini-4-carbon",
                              "--conversation", "c-1", "-p", "do it"])
        self.assertEqual((got.launch, got.model, got.conversation, got.prompt),
                         (["agy", "acp", "--add-dir", "/g"], "gemini-4-carbon", "c-1", "do it"))

    def test_missing_parts_are_none_or_empty(self):
        got = acp.split_argv(["agy", "acp", "-p", "x"])
        self.assertEqual((got.model, got.conversation, got.prompt), (None, None, "x"))


class DriveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.clock = Clock()
        self.db = self.tmp / "hub.db"
        self.hub = Hub(self.db, clock=self.clock)
        self.addCleanup(self.hub.close)
        cur = self.hub.db.execute(
            "INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, argv, started_at) "
            "VALUES (?, 'antigravity', ?, 'acme', 'ABC-1', 'ticket:ABC-1', ?, '[]', ?)",
            (WORKER, ORCH, str(self.tmp), T0.isoformat()))
        self.hub.join(WORKER, "antigravity", project="acme")
        self.wrun = dict(self.hub.db.execute("SELECT * FROM runs WHERE id = ?", (cur.lastrowid,)).fetchone())
        self.record = self.tmp / "record.jsonl"
        self.log_path = self.tmp / "run.log"

    def drive(self, scenario: dict, argv: list[str] | None = None, poll: float = 0.05) -> int:
        scenario = dict(scenario, record=str(self.record))
        path = self.tmp / "scenario.json"
        path.write_text(json.dumps(scenario), encoding="utf-8")
        launch = acp.split_argv(argv or [sys.executable, str(AGENT), "-p", "do the task"])
        env = dict(os.environ, FAKE_ACP_SCENARIO=str(path), ASF_HUB_SESSION=WORKER)
        with open(self.log_path, "a", encoding="utf-8") as log:
            proc = subprocess.Popen(launch.launch, cwd=self.tmp, env=env, stderr=log, **acp.PIPES)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            return acp.drive(self.hub, self.wrun, proc, launch, log, poll=poll)

    def received(self) -> list[dict]:
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def methods(self) -> list[str]:
        return [m["method"] for m in self.received() if "method" in m]

    def decide_when_asked(self, allow: bool) -> threading.Thread:
        def run() -> None:
            h = Hub(self.db, clock=self.clock)
            try:
                for _ in range(200):
                    open_ = permits.pending(h)
                    if open_:
                        permits.decide(h, open_[0]["id"], allow, "owner")
                        return
                    time.sleep(0.02)
            finally:
                h.close()
        t = threading.Thread(target=run)
        t.start()
        self.addCleanup(t.join, 5)
        return t

    def test_new_session_sets_auto_mode_model_and_prompts(self):
        argv = [sys.executable, str(AGENT), "--model", "gemini-4-carbon", "-p", "do the task"]
        self.assertEqual(self.drive({}, argv), 0)
        self.assertEqual(self.methods(), ["initialize", "session/new", "session/set_mode",
                                          "session/set_config_option", "session/prompt"])
        got = {m["method"]: m["params"] for m in self.received() if "method" in m}
        self.assertEqual(got["session/set_mode"]["modeId"], "auto")
        self.assertEqual((got["session/set_config_option"]["configId"],
                          got["session/set_config_option"]["value"]), ("model", "gemini-4-carbon"))
        self.assertEqual(got["session/prompt"]["prompt"], [{"type": "text", "text": "do the task"}])
        self.assertEqual(got["session/new"]["cwd"], str(self.tmp))

    def test_new_session_gets_the_hub_mcp_server_in_the_workers_name(self):
        self.drive({})
        new = next(m["params"] for m in self.received() if m.get("method") == "session/new")
        [server] = new["mcpServers"]
        self.assertEqual(server["name"], "asf-hub")
        self.assertIn({"name": "ASF_HUB_SESSION", "value": WORKER}, server["env"])

    def test_the_hub_mcp_server_reads_the_same_memory_as_the_supervisor(self):
        with patch.dict(os.environ, {"ASF_MEMORY_DIR": str(self.tmp / "mem")}):
            self.drive({})
        new = next(m["params"] for m in self.received() if m.get("method") == "session/new")
        [server] = new["mcpServers"]
        self.assertIn({"name": "ASF_MEMORY_DIR", "value": str(self.tmp / "mem")}, server["env"])
        self.assertIn({"name": "ASF_HUB_TOOL", "value": "antigravity"}, server["env"])

    def test_no_model_skips_the_config_option(self):
        self.drive({})
        self.assertNotIn("session/set_config_option", self.methods())

    def test_conversation_loads_instead_of_new(self):
        argv = [sys.executable, str(AGENT), "--conversation", "c-old", "-p", "go on"]
        self.assertEqual(self.drive({}, argv), 0)
        self.assertIn("session/load", self.methods())
        self.assertNotIn("session/new", self.methods())
        self.assertEqual(self.hub.db.execute("SELECT conversation FROM runs").fetchone()[0], "c-old")

    def test_session_id_is_stored_as_conversation(self):
        self.drive({"session": "s-42"})
        self.assertEqual(self.hub.db.execute("SELECT conversation FROM runs").fetchone()[0], "s-42")

    def test_malformed_params_from_the_agent_do_not_crash_the_supervisor(self):
        sent: list[dict] = []
        session = acp._Session(self.hub, self.wrun, None, open(os.devnull, "w", encoding="utf-8"), poll=0.01)
        self.addCleanup(session.log.close)
        session.send = sent.append
        session.handle({"jsonrpc": "2.0", "method": "session/update", "params": "not an object"})
        session.handle({"jsonrpc": "2.0", "method": "session/update", "params": {"update": ["x"]}})
        session.inbox.put({"jsonrpc": "2.0", "id": 5, "method": "session/request_permission", "params": "x"})
        session.inbox.put(None)
        with self.assertRaises(acp.AcpError):
            session.call("session/prompt", {}, timeout=None)
        self.assertEqual(permits.pending(self.hub), [])

    def test_a_worker_that_exits_while_the_hub_is_busy_closes_its_request(self):
        from unittest.mock import patch
        from asf_hub.store import HubBusy
        session = acp._Session(self.hub, self.wrun, None, open(os.devnull, "w", encoding="utf-8"), poll=0.01)
        self.addCleanup(session.log.close)
        session.send = lambda msg: None
        session.inbox.put({"jsonrpc": "2.0", "id": 5, "method": "session/request_permission",
                           "params": {"toolCall": {"title": "git push"}}})
        session.inbox.put(None)
        real_get, calls = acp.permits.get, []

        def busy_after_ask(h, perm_id):
            calls.append(perm_id)
            if len(calls) > 1:
                raise HubBusy("busy")
            return real_get(h, perm_id)

        with patch.object(acp.permits, "get", side_effect=busy_after_ask), self.assertRaises(acp.AcpError):
            session.call("session/prompt", {}, timeout=None)
        self.assertEqual([p["state"] for p in acp.permits.decided(self.hub)], ["gone"])

    def test_tool_call_updates_status_at_most_once_a_minute(self):
        self.drive({"updates": [{"sessionUpdate": "tool_call", "kind": "edit", "title": "File a.py"},
                                {"sessionUpdate": "tool_call", "kind": "execute", "title": "pytest"}]})
        w = self.hub.session(WORKER)
        self.assertEqual((w["state"], w["status"]), ("working", "edit: File a.py"))

    def test_tool_call_does_not_overwrite_done(self):
        self.hub.set_status(WORKER, "done", "finished")
        self.drive({"updates": [{"sessionUpdate": "tool_call", "kind": "edit", "title": "File a.py"}]})
        self.assertEqual(self.hub.session(WORKER)["state"], "done")

    def test_usage_is_stored_on_the_run(self):
        self.drive({"updates": [{"sessionUpdate": "usage_update", "used": 900, "size": 1048576,
                                 "_meta": {"antigravity": {"turnUsage": {"inputTokens": 80, "totalTokens": 90}}}}]})
        usage = json.loads(self.hub.db.execute("SELECT usage FROM runs").fetchone()[0])
        self.assertEqual((usage["inputTokens"], usage["outputTokens"], usage["totalTokens"]), (120, 30, 200))

    def test_permission_request_waits_for_decision_and_replies_allow(self):
        self.decide_when_asked(True)
        self.assertEqual(self.drive({"permission": True}), 0)
        reply = next(m for m in self.received() if m.get("id") == "p1")
        self.assertEqual(reply["result"], {"outcome": {"outcome": "selected", "optionId": "allow"}})
        [p] = self.hub.db.execute("SELECT * FROM permissions").fetchall()
        self.assertEqual((p["title"], p["reason"], p["state"]),
                         ("git push origin HEAD", "git push: needs the owner's yes", "allowed"))

    def test_denied_permission_replies_deny_option(self):
        self.decide_when_asked(False)
        self.drive({"permission": True})
        reply = next(m for m in self.received() if m.get("id") == "p1")
        self.assertEqual(reply["result"]["outcome"]["optionId"], "deny")

    def test_turn_ended_while_asking_does_not_hang_and_closes_the_request(self):
        done: list[int] = []
        t = threading.Thread(target=lambda: done.append(self.drive({"permission": True, "end_turn_while_asking": True}, poll=0.05)),
                             daemon=True)
        t.start()
        t.join(10)
        self.assertEqual(done, [1])
        self.assertEqual(self.hub.db.execute("SELECT state FROM permissions").fetchone()[0], "gone")

    def test_parallel_requests_are_answered_as_each_is_decided(self):
        done: list[int] = []
        t = threading.Thread(target=lambda: done.append(self.drive({"permission": True, "two_permissions": True})),
                             daemon=True)
        t.start()
        h = Hub(self.db, clock=self.clock)
        self.addCleanup(h.close)
        first, second = self.wait_for(lambda: len(permits.pending(h)) == 2 and sorted(
            p["id"] for p in permits.pending(h)))
        permits.decide(h, first, True, "owner")
        self.wait_for(lambda: self.replied_to("p1"))
        self.assertFalse(self.replied_to("p2"))
        permits.decide(h, second, False, "owner")
        t.join(10)
        self.assertEqual(done, [0])
        replies = [m for m in self.received() if m.get("id") in ("p1", "p2") and "method" not in m]
        self.assertEqual([(m["id"], m["result"]["outcome"]["optionId"]) for m in replies],
                         [("p1", "allow"), ("p2", "deny")])

    def open_session(self) -> tuple[acp._Session, list[dict]]:
        sent: list[dict] = []
        silent = SimpleNamespace(stdout=iter(threading.Event().wait, None))
        session = acp._Session(self.hub, self.wrun, silent, open(os.devnull, "w", encoding="utf-8"), poll=0.01)
        self.addCleanup(session.log.close)
        session.send = sent.append
        for req_id in ("p1", "p2"):
            session.inbox.put({"jsonrpc": "2.0", "id": req_id, "method": "session/request_permission",
                               "params": {"toolCall": {"title": f"glab mr create {req_id}"}}})
        return session, sent

    def test_every_open_request_closes_when_the_turn_ends(self):
        session, sent = self.open_session()
        session.inbox.put({"jsonrpc": "2.0", "id": 1, "result": {"stopReason": "cancelled"}})
        self.assertEqual(session.call("session/prompt", {}, timeout=None), {"stopReason": "cancelled"})
        self.assertEqual([p["decided_by"] for p in permits.decided(self.hub)], ["turn ended"] * 2)
        answers = {m["id"]: m["result"]["outcome"] for m in sent if m.get("id") in ("p1", "p2")}
        self.assertEqual(answers, {"p1": {"outcome": "cancelled"}, "p2": {"outcome": "cancelled"}})

    def test_every_open_request_closes_when_the_worker_exits(self):
        session, sent = self.open_session()
        session.inbox.put(None)
        with self.assertRaises(acp.AcpError):
            session.call("session/prompt", {}, timeout=None)
        self.assertEqual([p["decided_by"] for p in permits.decided(self.hub)], ["worker exited"] * 2)

    def test_every_open_request_closes_at_the_turn_deadline(self):
        session, sent = self.open_session()
        with self.assertRaises(acp.AcpError):
            session.call("session/prompt", {}, timeout=0.3)
        self.assertEqual([p["decided_by"] for p in permits.decided(self.hub)], ["turn timed out"] * 2)
        self.assertEqual(len([m for m in sent if m.get("id") in ("p1", "p2")]), 2)

    def test_an_error_while_answering_closes_the_other_open_requests(self):
        session, sent = self.open_session()

        def pipe_closed(msg: dict) -> None:
            if msg.get("id") == "p1":
                raise acp.AcpError("the agent closed its input")
            sent.append(msg)

        session.send = pipe_closed
        h = Hub(self.db, clock=self.clock)
        self.addCleanup(h.close)

        def decide_first() -> None:
            for _ in range(200):
                open_ = sorted(p["id"] for p in permits.pending(h))
                if len(open_) == 2:
                    permits.decide(h, open_[0], True, "owner")
                    return
                time.sleep(0.02)

        t = threading.Thread(target=decide_first)
        t.start()
        self.addCleanup(t.join, 5)
        with self.assertRaises(acp.AcpError):
            session.call("session/prompt", {}, timeout=5)
        self.assertEqual(permits.pending(self.hub), [])

    def test_a_locked_hub_while_closing_still_closes_and_answers_the_rest(self):
        session, sent = self.open_session()
        session.inbox.put({"jsonrpc": "2.0", "id": 1, "result": {"stopReason": "end_turn"}})
        real_close, calls = acp.permits.close, []

        def locked_once(h, perm_id, why):
            calls.append(perm_id)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            real_close(h, perm_id, why)

        with patch.object(acp.permits, "close", side_effect=locked_once):
            self.assertEqual(session.call("session/prompt", {}, timeout=None), {"stopReason": "end_turn"})
        self.assertEqual(len(permits.pending(self.hub)), 1)
        self.assertEqual(sorted(m["id"] for m in sent if m.get("id") in ("p1", "p2")), ["p1", "p2"])

    def replied_to(self, req_id: str) -> bool:
        return self.record.exists() and any(m.get("id") == req_id and "method" not in m for m in self.received())

    def wait_for(self, check, timeout: float = 5.0):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            got = check()
            if got:
                return got
            time.sleep(0.02)
        self.fail("timed out waiting")

    def test_request_closed_elsewhere_answers_cancelled(self):
        def close_when_asked() -> None:
            h = Hub(self.db, clock=self.clock)
            try:
                for _ in range(200):
                    open_ = permits.pending(h)
                    if open_:
                        permits.close(h, open_[0]["id"], "worker exited")
                        return
                    time.sleep(0.02)
            finally:
                h.close()
        t = threading.Thread(target=close_when_asked)
        t.start()
        self.addCleanup(t.join, 5)
        self.drive({"permission": True})
        reply = next(m for m in self.received() if m.get("id") == "p1")
        self.assertEqual(reply["result"], {"outcome": {"outcome": "cancelled"}})

    def test_unknown_agent_request_gets_method_not_found(self):
        self.assertEqual(self.drive({"unknown_request": True}), 0)
        reply = next(m for m in self.received() if m.get("id") == "u1")
        self.assertEqual(reply["error"]["code"], -32601)

    def test_non_json_line_is_logged_and_skipped(self):
        self.assertEqual(self.drive({"garbage": True}), 0)
        self.assertIn("not json at all", self.log_path.read_text(encoding="utf-8"))

    def test_agent_exit_while_asking_closes_permission_as_gone(self):
        self.assertNotEqual(self.drive({"permission": True, "exit_on_permission": True}), 0)
        [p] = self.hub.db.execute("SELECT state FROM permissions").fetchall()
        self.assertEqual(p["state"], "gone")

    def test_stop_reason_other_than_end_turn_exits_1(self):
        self.assertEqual(self.drive({"stop": "refusal"}), 1)
        self.assertIn("refusal", self.log_path.read_text(encoding="utf-8"))

    def test_agent_error_on_setup_exits_1_and_logs_it(self):
        argv = [sys.executable, str(AGENT), "--model", "x", "-p", "go"]
        self.assertEqual(self.drive({"bad_model": True}, argv), 1)
        self.assertIn("Unknown model ID: x", self.log_path.read_text(encoding="utf-8"))
        self.assertNotIn("session/prompt", self.methods())

    def test_every_message_goes_to_the_log(self):
        self.drive({"session": "s-42"})
        lines = [json.loads(x) for x in self.log_path.read_text(encoding="utf-8").splitlines() if x.startswith("{")]
        self.assertTrue(any(m.get("method") == "initialize" for m in lines))
        self.assertEqual({m["at"][:19] for m in lines}, {T0.isoformat()[:19]})
        self.assertTrue(any((m.get("result") or {}).get("sessionId") == "s-42" for m in lines))


if __name__ == "__main__":
    unittest.main()
