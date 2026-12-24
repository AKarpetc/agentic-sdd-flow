"""One event model for Claude Code transcripts, `claude -p` logs and Antigravity ACP logs."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, dispatch, events
from asf_hub.store import Hub


def assistant(msg_id: str, req: str, block: dict, usage: dict | None = None, at: str = "2026-12-21T10:00:00Z") -> dict:
    message = {"id": msg_id, "model": "claude-opus-5-5", "content": [block]}
    if usage:
        message["usage"] = usage
    return {"type": "assistant", "requestId": req, "timestamp": at, "message": message}


CLAUDE = [
    {"type": "attachment", "attachment": {}},
    {"type": "user", "timestamp": "2026-12-21T09:59:00Z", "message": {"role": "user", "content": "Fix the bug"}},
    assistant("m1", "r1", {"type": "thinking", "thinking": "hmm"}),
    assistant("m1", "r1", {"type": "text", "text": "Looking at it."},
              {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100}),
    assistant("m1", "r1", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest -q"}},
              {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 100}),
    {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
    assistant("m2", "r2", {"type": "tool_use", "id": "t2", "name": "Edit", "input": {"file_path": "/w/app.py"}},
              {"input_tokens": 3, "output_tokens": 7, "cache_creation_input_tokens": 50}),
    assistant("m2", "r2", {"type": "tool_use", "id": "t3", "name": "Read", "input": {"file_path": "/w/b.py"}}),
    assistant("m2", "r2", {"type": "tool_use", "id": "t4", "name": "Agent", "input": {"description": "review"}}),
    assistant("m2", "r2", {"type": "tool_use", "id": "t5", "name": "mcp__asf-hub__hub_post",
                           "input": {"text": "done"}}),
    {"type": "result", "subtype": "success", "result": "Fixed.", "timestamp": "2026-12-21T10:05:00Z",
     "usage": {"input_tokens": 13, "output_tokens": 27}},
]

ACP = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
    {"jsonrpc": "2.0", "id": 4, "method": "session/prompt",
     "params": {"sessionId": "s", "prompt": [{"type": "text", "text": "Do LIVE-1"}]}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "agent_message_chunk", "messageId": "step-1", "content": {"type": "text", "text": "Creat"}}}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "agent_message_chunk", "messageId": "step-1", "content": {"type": "text", "text": "ing."}}}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "tool_call", "toolCallId": "c1", "kind": "edit", "title": "File live.txt",
        "status": "in_progress", "locations": [{"path": "/w/live.txt"}]}}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "edit", "title": "File live.txt",
        "status": "completed", "locations": [{"path": "/w/live.txt"}]}}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "tool_call", "toolCallId": "c2", "kind": "execute", "title": "git push origin x",
        "rawInput": {"CommandLine": "git push origin x"}}}},
    {"jsonrpc": "2.0", "id": "1", "method": "session/request_permission",
     "params": {"toolCall": {"title": "git push origin x"}}},
    {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "usage_update", "used": 900,
        "_meta": {"antigravity": {"turnUsage": {"inputTokens": 80, "outputTokens": 9}}}}}},
    {"jsonrpc": "2.0", "id": 4, "result": {"stopReason": "end_turn", "usage": {
        "inputTokens": 120, "outputTokens": 30, "cachedReadTokens": 50, "totalTokens": 200}}},
]


def write(lines: list, extra: str = "") -> Path:
    tmp = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8")
    tmp.write("\n".join(json.dumps(x) for x in lines) + "\n" + extra)
    tmp.close()
    return Path(tmp.name)


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.claude = write(CLAUDE, "not json\n")
        self.acp = write(ACP, "[acp] turn ended\n")
        self.addCleanup(self.claude.unlink)
        self.addCleanup(self.acp.unlink)

    def kinds(self, path: Path) -> list[tuple[str, str]]:
        return [(e["kind"], e["text"]) for e in events.read(path) if e["kind"] != "usage"]

    def test_claude_transcript_becomes_events(self):
        self.assertEqual(self.kinds(self.claude), [
            ("prompt", "Fix the bug"), ("message", "Looking at it."), ("command", "pytest -q"),
            ("edit", "/w/app.py"), ("read", "/w/b.py"), ("subagent", "review"),
            ("tool", "mcp__asf-hub__hub_post"), ("result", "Fixed.")])
        edit = next(e for e in events.read(self.claude) if e["kind"] == "edit")
        self.assertEqual((edit["tool"], edit["path"], edit["id"]), ("Edit", "/w/app.py", "t2"))

    def test_claude_usage_counts_each_message_once_last_line_wins(self):
        total = events.usage_total(events.read(self.claude))
        self.assertEqual(total, {"input": 13, "output": 27, "cacheRead": 100, "cacheWrite": 50})

    def test_claude_lines_without_ids_are_separate_messages(self):
        line = lambda uuid: {"type": "assistant", "uuid": uuid, "timestamp": "2026-12-21T10:00:00Z",
                             "message": {"role": "assistant", "content": [{"type": "text", "text": "No response."}],
                                         "usage": {"input_tokens": 1, "output_tokens": 2}}}
        path = write([line("u1"), line("u2")])
        self.addCleanup(path.unlink)
        read = events.read(path)
        self.assertEqual([e["kind"] for e in read].count("message"), 2)
        self.assertEqual(events.usage_total(read)["output"], 4)

    def test_acp_log_becomes_the_same_events(self):
        self.assertEqual(self.kinds(self.acp), [
            ("prompt", "Do LIVE-1"), ("message", "Creating."), ("edit", "/w/live.txt"),
            ("command", "git push origin x"), ("permission", "git push origin x"), ("result", "end_turn")])

    def test_acp_usage_is_the_turn_total(self):
        self.assertEqual(events.usage_total(events.read(self.acp)),
                         {"input": 120, "output": 30, "cacheRead": 50, "cacheWrite": 0})

    def test_last_action_skips_messages_and_usage(self):
        self.assertEqual(events.last_action(events.read(self.acp))["text"], "git push origin x")
        self.assertEqual(events.last_action(events.read(self.claude))["kind"], "tool")
        self.assertIsNone(events.last_action([]))

    def test_times_with_z_are_read_as_utc_offsets(self):
        from datetime import datetime
        [prompt] = [e for e in events.read(self.claude) if e["kind"] == "prompt"]
        self.assertEqual(datetime.fromisoformat(prompt["at"]).utcoffset().total_seconds(), 0)

    def test_missing_or_empty_file_reads_as_no_events(self):
        self.assertEqual(events.read(Path("/nonexistent/x.log")), [])
        empty = write([])
        self.addCleanup(empty.unlink)
        self.assertEqual(events.read(empty), [])

    def test_long_text_is_cut_and_masked(self):
        line = assistant("m9", "r9", {"type": "tool_use", "id": "t9", "name": "Bash",
                                      "input": {"command": "curl -H 'token: abcdefgh12345' " + "x " * 400}})
        path = write([line])
        self.addCleanup(path.unlink)
        [e] = [e for e in events.read(path) if e["kind"] == "command"]
        self.assertLessEqual(len(e["text"]), events.MAX_TEXT)
        self.assertNotIn("abcdefgh12345", e["text"])


class FullTextTest(unittest.TestCase):
    def full(self, text: str, limit: int | None = None) -> str:
        path = write([assistant("m9", "r9", {"type": "text", "text": text})])
        self.addCleanup(path.unlink)
        [e] = [e for e in events.read(path, full=True) if e["kind"] == "message"]
        return e["text"]

    def test_full_text_keeps_lines_and_length_and_hides_tokens(self):
        text = "First line\n\n    code()\n" + "word " * 200 + "\ntoken=abcdefgh12345"
        got = self.full(text)
        self.assertTrue(got.startswith("First line\n\n    code()\n"))
        self.assertGreater(len(got), 1000)
        self.assertNotIn("abcdefgh12345", got)

    def test_full_text_ends_with_a_mark_where_it_is_cut(self):
        got = self.full("x y " * 10_000)
        self.assertEqual(len(got), events.MAX_FULL_TEXT)
        self.assertTrue(got.endswith("…"))

    def test_streamed_chunks_join_into_one_full_message(self):
        def chunk(text: str) -> dict:
            return {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk", "messageId": "m1", "content": {"text": text}}}}
        path = write([chunk("one\n"), chunk("two")])
        self.addCleanup(path.unlink)
        self.assertEqual([e["text"] for e in events.read(path, full=True)], ["one\ntwo"])
        self.assertEqual([e["text"] for e in events.read(path)], ["one two"])


class RobustTest(unittest.TestCase):
    def test_odd_shapes_never_raise(self):
        lines = [
            {"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": "lots"}, "content": "text"}},
            {"type": "assistant", "message": {"id": "b", "usage": ["x"], "content": [{"type": "tool_use"}]}},
            {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk", "content": "plain"}}},
        ]
        for chunk in (lines[:2], [lines[2], {"jsonrpc": "2.0", "id": 1, "result": {"stopReason": "x", "usage": 5}},
                                  {"jsonrpc": "2.0", "method": "session/update",
                                   "params": {"update": {"sessionUpdate": "usage_update", "_meta": "no"}}}]):
            path = write(chunk)
            self.addCleanup(path.unlink)
            got = events.read(path)
            self.assertIsInstance(got, list)
            events.usage_total(got)

    def test_tail_reads_only_the_end_of_a_big_log(self):
        path = write([{"type": "user", "message": {"content": f"prompt {i}"}} for i in range(2000)])
        self.addCleanup(path.unlink)
        tail = events.read(path, tail_bytes=2000)
        self.assertLess(len(tail), 100)
        self.assertEqual(tail[-1]["text"], "prompt 1999")


class SurfacesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        self.log = Path(tmp.name) / "runs" / "1.log"
        self.log.parent.mkdir(parents=True)
        self.log.write_text("\n".join(json.dumps(x) for x in CLAUDE) + "\n", encoding="utf-8")
        self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, cwd, argv, state, log, "
                            "started_at) VALUES ('w1', 'claude', 'orch', 'acme', 'ABC-1', '/w', '[]', 'exited', ?, "
                            "'2026-12-21T10:00:00+00:00')", (str(self.log),))

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_cli_events_by_run_id_and_kinds(self):
        code, out = self.run_cli("events", "1", "--kinds", "command,edit")
        self.assertEqual(code, 0)
        self.assertIn("command  pytest -q", out)
        self.assertIn("edit  /w/app.py", out)
        self.assertNotIn("Looking at it", out)
        code, out = self.run_cli("events", str(self.log), "--json", "--limit", "2")
        self.assertEqual([e["kind"] for e in json.loads(out)], ["tool", "result"])

    def test_team_shows_last_action_and_tokens_from_the_log(self):
        [t] = dispatch.team(self.hub, "orch")
        line = dispatch.team_line(t)
        self.assertIn("last action: tool mcp__asf-hub__hub_post", line)
        self.assertIn("tokens in 13 / out 27", line)

    def test_finished_claude_run_gets_usage_from_its_log(self):
        dispatch.record_usage(self.hub, 1)
        usage = json.loads(self.hub.db.execute("SELECT usage FROM runs WHERE id = 1").fetchone()[0])
        self.assertEqual((usage["input"], usage["output"]), (13, 27))


if __name__ == "__main__":
    unittest.main()
