"""The report over Claude Code's own transcripts: what a period of work looked like, in counts."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _paths

report = _paths.load_module("session_report", os.path.join(_paths.CORE_BIN, "session-report.py"))
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def at(**ago) -> str:
    return (NOW - timedelta(**ago)).isoformat().replace("+00:00", "Z")


def usage(message_id: str, when: str, output: int, model: str = "claude-opus-5-6", content: list | None = None) -> dict:
    return {"type": "assistant", "timestamp": when, "message": {
        "id": message_id, "model": model, "content": content or [], "usage": {"input_tokens": 0, "output_tokens": output}}}


def prompts(count: int, **ago) -> list[dict]:
    return [{"type": "user", "timestamp": at(**(ago or {"hours": 1})), "origin": {"kind": "human"}, "promptSource": "typed",
             "message": {"content": "do it"}} for _ in range(count)]


def result(text: str, when: str) -> dict:
    return {"type": "user", "timestamp": when, "message": {"content": [
        {"type": "tool_result", "is_error": True, "content": text}]}}


class SessionReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name: str, *entries: dict, raw: str = "") -> None:
        path = self.root / "-work-acme" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in entries) + raw, encoding="utf-8")
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))

    def collect(self, days: int = 14) -> dict:
        return report.collect(self.root, NOW - timedelta(days=days), NOW)

    def test_prompts_interrupts_and_compactions_are_counted(self):
        self.write("s1.jsonl",
                   *prompts(2), {**prompts(1)[0], "message": {"content": [{"type": "text", "text": "with a picture"}]}},
                   {"type": "user", "timestamp": at(hours=3), "promptSource": "sdk", "message": {"content": "claude -p"}},
                   {"type": "user", "timestamp": at(hours=3), "isMeta": True, "message": {"content": "meta"}},
                   {"type": "user", "timestamp": at(hours=3), "isCompactSummary": True, "message": {"content": "so far"}},
                   {"type": "user", "timestamp": at(hours=3), "promptSource": "system",
                    "origin": {"kind": "task-notification"}, "message": {"content": "<task-notification>"}},
                   {"type": "user", "timestamp": at(hours=3), "message": {"content": "<local-command-stdout>ok"}},
                   {"type": "user", "timestamp": at(hours=2), "message": {"content": [
                       {"type": "text", "text": "[Request interrupted by user for tool use]"}]}},
                   {"type": "system", "subtype": "compact_boundary", "timestamp": at(hours=1),
                    "compactMetadata": {"trigger": "auto", "preTokens": 300000}}, raw="{broken\n")
        got = self.collect()
        self.assertEqual((got["sessions"], got["prompts"], got["scripted"], got["interrupts"]), (1, 3, 1, 1))
        self.assertEqual(got["compactions"], {"auto": 1, "manual": 0, "medianTokens": 300000})

    def test_entries_outside_the_period_do_not_count(self):
        self.write("s1.jsonl", *prompts(1, days=20), *prompts(1, days=1))
        self.assertEqual(self.collect()["prompts"], 1)

    def test_tokens_cost_once_per_message_and_subagents_apart(self):
        self.write("s1.jsonl", usage("m1", at(hours=2), 10), usage("m1", at(hours=2), 1_000_000),
                   usage("m2", at(hours=1), 5, model="unknown-model"))
        self.write("s1/subagents/agent-a.jsonl", usage("m3", at(hours=1), 500_000))
        got = self.collect()
        self.assertEqual(got["cost"], {"sessions": 20.0, "subagents": 10.0, "unpriced": ["unknown-model"]})
        self.assertEqual(got["sessions"], 1)

    def test_a_message_copied_into_a_resumed_session_counts_once(self):
        for name in ("s1.jsonl", "s2.jsonl"):
            self.write(name, usage("m1", at(hours=2), 1_000_000))
        self.assertEqual(self.collect()["cost"]["sessions"], 20.0)

    def test_errors_are_grouped_and_denials_counted(self):
        self.write("s1.jsonl", result("Unknown skill: acme", at(hours=1)), result("Unknown skill: acme", at(hours=1)),
                   result("Permission for this action was denied by the classifier", at(hours=1)),
                   result("bad token=sk-ant-abcdefghijklmnopqrstuvwxyz0123456789", at(hours=1)))
        got = self.collect()
        self.assertEqual((got["errors"], got["denied"]), (4, 1))
        self.assertEqual(got["topErrors"][0], ["Unknown skill: acme", 2])
        self.assertNotIn("sk-ant-abcdefghijklmnopqrstuvwxyz0123456789", json.dumps(got))

    def test_skills_agents_and_hook_times(self):
        self.write("s1.jsonl", usage("m1", at(hours=1), 1, content=[
            {"type": "tool_use", "name": "Skill", "input": {"skill": "acme:review"}},
            {"type": "tool_use", "name": "Agent", "input": {}}]),
            *({"type": "attachment", "timestamp": at(hours=1), "attachment": {
                "type": "hook_success", "hookEvent": "PostToolUse", "durationMs": ms}} for ms in (10, 20, 90)),
            {"type": "attachment", "timestamp": at(hours=1), "attachment": {
                "type": "hook_cancelled", "hookEvent": "PostToolUse"}},
            {"type": "system", "subtype": "stop_hook_summary", "timestamp": at(hours=1),
             "hookInfos": [{"durationMs": 40}, {}]})
        got = self.collect()
        self.assertEqual((got["skills"], got["agents"]), ([["acme:review", 1]], [["general-purpose", 1]]))
        self.assertEqual(got["hooks"], {"PostToolUse": {"runs": 3, "p50": 20, "p95": 90, "cancelled": 1},
                                        "Stop": {"runs": 1, "p50": 40, "p95": 40, "cancelled": 0}})

    def test_a_saved_report_is_compared_per_day(self):
        self.write("s1.jsonl", *prompts(14))
        saved = self.root / "out" / "before.json"
        out = io.StringIO()
        with redirect_stdout(out):
            code = report.main(["--root", str(self.root), "--days", "14", "--save", str(saved)], now=NOW)
            self.assertEqual(code, 0)
            report.main(["--root", str(self.root), "--days", "7", "--against", str(saved)], now=NOW)
        self.assertIn("prompts: 2.0 a day, was 1.0", out.getvalue())

    def test_a_time_without_a_zone_is_skipped(self):
        self.write("s1.jsonl", {**prompts(1)[0], "timestamp": "2026-12-25T10:00:00"}, *prompts(1))
        self.assertEqual(self.collect()["prompts"], 1)

    def test_a_period_of_nothing_or_a_foreign_file_is_one_line(self):
        foreign = self.root / "foreign.json"
        foreign.write_text('{"days": 0}')
        for argv in (["--days", "0"], ["--against", str(foreign)]):
            err = io.StringIO()
            with self.subTest(argv=argv), redirect_stderr(err), redirect_stdout(io.StringIO()):
                self.assertEqual(report.main(["--root", str(self.root), *argv], now=NOW), 2)
                self.assertEqual(len(err.getvalue().splitlines()), 1)
        with redirect_stdout(io.StringIO()):
            saved = self.root / "tiny.json"
            self.assertEqual(report.main(["--root", str(self.root), "--days", "0.001", "--save", str(saved)], now=NOW), 0)
            self.assertEqual(report.main(["--root", str(self.root), "--against", str(saved)], now=NOW), 0)

    def test_an_empty_period_is_reported(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(report.main(["--root", str(self.root)], now=NOW), 0)
        self.assertIn("sessions 0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
