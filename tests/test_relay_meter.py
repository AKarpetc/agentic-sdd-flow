"""Context fill of a worker from its log: Claude stream-json and the Antigravity ACP stream."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import events, relay

WINDOWS = {"default": 200000, "[1m]": 1000000}


def assistant(inp: int, read: int, write: int, mid: str) -> dict:
    return {"type": "assistant", "message": {"id": mid, "model": "claude-opus-5-5", "role": "assistant",
                                             "content": [{"type": "text", "text": "ok"}],
                                             "usage": {"input_tokens": inp, "cache_read_input_tokens": read,
                                                       "cache_creation_input_tokens": write, "output_tokens": 9}}}


class MeterTest(unittest.TestCase):
    def write(self, lines: list[dict]) -> Path:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8")
        tmp.write("\n".join(json.dumps(x) for x in lines) + "\n")
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink)
        return Path(tmp.name)

    def test_claude_context_is_the_last_answer_input_with_cache(self):
        log = self.write([{"type": "system", "subtype": "init", "model": "claude-opus-5-5"},
                          assistant(1000, 50000, 2000, "m1"), assistant(1200, 60000, 0, "m2")])
        self.assertEqual(events.context(log), {"used": 61200, "size": None, "model": "claude-opus-5-5"})

    def test_acp_context_is_the_last_usage_update(self):
        def update(used: int, size: int) -> dict:
            return {"jsonrpc": "2.0", "method": "session/update",
                    "params": {"update": {"sessionUpdate": "usage_update", "used": used, "size": size}}}
        log = self.write([{"jsonrpc": "2.0", "id": 1, "method": "initialize"}, update(1000, 1048576),
                          update(357187, 1048576)])
        self.assertEqual(events.context(log), {"used": 357187, "size": 1048576, "model": ""})

    def test_no_usage_gives_zero(self):
        log = self.write([{"type": "system", "subtype": "init"}])
        self.assertEqual(events.context(log), {"used": 0, "size": None, "model": ""})
        self.assertEqual(events.context(Path("/nonexistent/run.log")), {"used": 0, "size": None, "model": ""})

    def test_window_by_model_substring_and_overflow(self):
        self.assertEqual(relay.window("claude-opus-5-5[1m]", WINDOWS, 10), 1000000)
        self.assertEqual(relay.window("claude-sonnet-5-5", WINDOWS, 10), 200000)
        self.assertEqual(relay.window("claude-sonnet-5-5", WINDOWS, 250000), 1000000)

    def test_fill(self):
        self.assertAlmostEqual(relay.fill({"used": 140000, "size": None, "model": "claude-x"}, WINDOWS), 0.7)
        self.assertAlmostEqual(relay.fill({"used": 524288, "size": 1048576, "model": ""}, WINDOWS), 0.5)


if __name__ == "__main__":
    unittest.main()
