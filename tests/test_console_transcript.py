"""asf-console: one worker's conversation out of its brief, Claude transcript or log, and hub messages."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from asf_console import transcript

CONV = "0f0e0d0c-1111-2222-3333-444455556666"
WORKER = "acme-abc-1-claude"


def user(text: str, at: str) -> dict:
    return {"type": "user", "timestamp": at, "message": {"role": "user", "content": text}}


def assistant(mid: str, block: dict, at: str) -> dict:
    return {"type": "assistant", "timestamp": at, "requestId": mid,
            "message": {"id": mid, "content": [block], "usage": {"input_tokens": 5}}}


def say(mid: str, text: str, at: str) -> dict:
    return assistant(mid, {"type": "text", "text": text}, at)


def acp(update: dict) -> dict:
    return {"jsonrpc": "2.0", "method": "session/update", "params": {"update": update}}


def message(sender: str, to: str, text: str, at: str, kind: str = "update") -> dict:
    return {"id": 1, "at": at, "sender": sender, "recipient": to, "kind": kind, "text": text}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.dir / "claude")})
        env.start()
        self.addCleanup(env.stop)
        self.brief = self.dir / "my briefs" / "ABC-1.md"
        self.brief.parent.mkdir()
        self.brief.write_text("# ABC-1\n\nAdd paging.\n", encoding="utf-8")

    def lines(self, path: Path, entries: list[dict]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        return path

    def transcript(self, entries: list[dict], conversation: str = CONV) -> Path:
        return self.lines(self.dir / "claude" / "projects" / "-src-acme" / f"{conversation}.jsonl", entries)

    def run_row(self, id_: int = 1, started: str = "2026-12-24T10:00:00+00:00", **kw) -> dict:
        prompt = f"You are worker {WORKER} (claude).\n\nTask ABC-1. Read the brief {self.brief} first: it holds the task."
        return {"id": id_, "name": WORKER, "tool": "claude", "started_at": started, "conversation": CONV,
                "log": str(self.dir / f"{id_}.log"), "argv": json.dumps(["claude", "-p", prompt]), **kw}

    def kinds(self, events: list[dict]) -> list[tuple]:
        return [(e["kind"], e["text"]) for e in events]


class ClaudeTest(Base):
    def test_the_brief_comes_first_and_hub_messages_stand_by_their_time(self):
        self.transcript([user(f"You are worker {WORKER} (claude).", "2026-12-24T10:00:01.500Z"),
                         say("m1", "Reading", "2026-12-24T10:00:05.000Z"),
                         say("m2", "Paging\nis in", "2026-12-24T10:09:00.000Z")])
        got = transcript.collect([self.run_row()], [
            message("owner", WORKER, "Use cursors", "2026-12-24T10:05:00+00:00", "request"),
            message(WORKER, "orch", "Which size?", "2026-12-24T10:04:00+00:00", "question")])
        self.assertEqual(self.kinds(got), [("task", "# ABC-1\n\nAdd paging."), ("message", "Reading"),
                                           ("hub_out", "Which size?"), ("hub_in", "Use cursors"),
                                           ("message", "Paging\nis in")])
        self.assertEqual([(e["who"], e["tool"]) for e in got if e["kind"].startswith("hub")],
                         [("orch", "question"), ("owner", "request")])

    def test_a_conversation_resumed_by_a_second_run_is_shown_once_without_the_service_prompts(self):
        self.transcript([user(f"You are worker {WORKER} (claude).", "2026-12-24T10:00:01Z"),
                         say("m1", "Done", "2026-12-24T10:01:00Z"),
                         user("Instruction from orchestrator owner (through the hub): fix it\nCarry it out", "2026-12-24T11:00:01Z"),
                         say("m2", "Fixed", "2026-12-24T11:01:00Z")])
        got = transcript.collect([self.run_row(2, "2026-12-24T11:00:00+00:00"), self.run_row(1)],
                                 [message("owner", WORKER, "fix it", "2026-12-24T11:00:00+00:00", "request")])
        self.assertEqual(self.kinds(got)[1:], [("message", "Done"), ("hub_in", "fix it"), ("message", "Fixed")])

    def test_hub_calls_and_usage_are_left_out_and_tokens_are_hidden(self):
        self.transcript([assistant("m1", {"type": "tool_use", "id": "t1", "name": "mcp__plugin_x_asf-hub__hub_post",
                                          "input": {}}, "2026-12-24T10:00:02Z"),
                         assistant("m2", {"type": "tool_use", "id": "t2", "name": "Bash",
                                          "input": {"command": "curl -H 'token=abcdefgh12345'"}}, "2026-12-24T10:00:03Z")])
        [task, command] = transcript.collect([self.run_row()], [])
        self.assertEqual((command["kind"], command["tool"]), ("command", "Bash"))
        self.assertNotIn("abcdefgh12345", command["text"])

    def test_a_worker_that_has_just_started_shows_its_brief(self):
        self.assertEqual(self.kinds(transcript.collect([self.run_row(conversation=None)], [])),
                         [("task", "# ABC-1\n\nAdd paging.")])

    def test_a_missing_brief_is_named(self):
        self.brief.unlink()
        [task] = transcript.collect([self.run_row(conversation=None)], [])
        self.assertEqual((task["kind"], task["text"]), ("task", str(self.brief)))

    def test_the_conversation_of_a_running_worker_is_found_in_its_log(self):
        self.transcript([say("m1", "At work", "2026-12-24T10:00:05Z")])
        self.lines(self.dir / "1.log", [{"type": "system", "subtype": "init", "session_id": CONV}])
        self.assertEqual(self.kinds(transcript.collect([self.run_row(conversation=None)], []))[1:],
                         [("message", "At work")])

    def test_an_unchanged_transcript_is_read_once(self):
        path = self.transcript([say("m1", "One", "2026-12-24T10:00:05Z")])
        with patch.object(transcript.events, "read", wraps=transcript.events.read) as read:
            transcript.collect([self.run_row()], [])
            transcript.collect([self.run_row()], [])
            self.assertEqual(read.call_count, 1)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(say("m2", "Two", "2026-12-24T10:00:06Z")) + "\n")
            self.assertEqual(transcript.collect([self.run_row()], [])[-1]["text"], "Two")


class LogTest(Base):
    def test_a_log_without_times_comes_before_the_messages_of_its_run(self):
        self.lines(self.dir / "1.log", [
            {"jsonrpc": "2.0", "method": "session/prompt", "params": {"prompt": [{"text": f"You are worker {WORKER}"}]}},
            acp({"sessionUpdate": "agent_message_chunk", "messageId": "m1", "content": {"text": "First"}}),
            {"jsonrpc": "2.0", "id": 3, "result": {"stopReason": "end_turn"}}])
        self.lines(self.dir / "2.log", [
            acp({"sessionUpdate": "agent_message_chunk", "messageId": "m2", "content": {"text": "Second"}})])
        runs = [self.run_row(1, tool="antigravity"),
                self.run_row(2, "2026-12-24T11:00:00+00:00", tool="antigravity")]
        got = transcript.collect(runs, [message(WORKER, "all", "step", "2026-12-24T10:02:00+00:00"),
                                        message("owner", WORKER, "more", "2026-12-24T11:03:00+00:00")])
        self.assertEqual(self.kinds(got)[1:], [("message", "First"), ("hub_out", "step"), ("message", "Second"),
                                               ("hub_in", "more")])
        self.assertIsNone(got[1]["at"])

    def test_a_log_with_times_stands_between_the_hub_messages(self):
        self.lines(self.dir / "1.log", [
            {"at": "2026-12-24T10:01:00+00:00", **acp({"sessionUpdate": "agent_message_chunk", "messageId": "m1",
                                                       "content": {"text": "First"}})},
            {"at": "2026-12-24T10:03:00+00:00", **acp({"sessionUpdate": "agent_message_chunk", "messageId": "m2",
                                                       "content": {"text": "Second"}})}])
        got = transcript.collect([self.run_row(1, tool="antigravity")],
                                 [message(WORKER, "all", "step", "2026-12-24T10:02:00+00:00")])
        self.assertEqual(self.kinds(got)[1:], [("message", "First"), ("hub_out", "step"), ("message", "Second")])

    def test_a_claude_run_without_a_transcript_falls_back_to_its_log(self):
        self.lines(self.dir / "1.log", [say("m1", "Hello", ""), {"type": "result", "result": "Hello"}])
        self.assertEqual(self.kinds(transcript.collect([self.run_row()], []))[1:], [("message", "Hello")])

    def test_a_result_the_worker_did_not_say_is_kept(self):
        self.lines(self.dir / "1.log", [say("m1", "Hello", ""), {"type": "result", "subtype": "error_max_turns"}])
        self.assertEqual(self.kinds(transcript.collect([self.run_row()], []))[-1], ("result", "error_max_turns"))


if __name__ == "__main__":
    unittest.main()
