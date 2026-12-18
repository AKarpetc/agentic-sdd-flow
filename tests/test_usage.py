import json
import os
import tempfile
import unittest

import _paths  # noqa: F401  (puts scripts/ on sys.path)
import usage

FIXTURES = os.path.join(_paths.REPO_ROOT, "tests", "fixtures", "usage")

# Sums over the fixture's five unique message ids; the three repeated ids count once.
EXPECTED_ROW = {"model": "claude-opus-5-5", "input": 10, "cacheRead": 211358,
                "cacheWrite5m": 62764, "cacheWrite1h": 0, "output": 2428}

ROW = {"model": "claude-sonnet-5-5", "input": 1000, "cacheRead": 20000,
       "cacheWrite5m": 3000, "cacheWrite1h": 4000, "output": 500}


def fixture(name):
    return os.path.join(FIXTURES, name)


class UsageCase(unittest.TestCase):
    def setUp(self):
        self.pricing = usage.load_pricing()

    def write_transcript(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "agent.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path


class ReadTranscript(UsageCase):
    def test_duplicate_message_lines_count_once(self):
        rows = usage.read_transcript(fixture("subagent-transcript.jsonl"))
        self.assertEqual(rows, [EXPECTED_ROW])

    def test_truncated_last_line_is_ignored(self):
        with open(fixture("subagent-transcript.jsonl"), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        last = lines[-1]
        path = self.write_transcript("\n".join(lines[:-1]) + "\n" + last[: len(last) // 2])
        rows = usage.read_transcript(path)
        self.assertEqual(rows, [{"model": "claude-opus-5-5", "input": 8, "cacheRead": 153396,
                                 "cacheWrite5m": 57962, "cacheWrite1h": 0, "output": 1895}])

    def test_message_with_all_zero_usage_adds_no_row(self):
        line = {"type": "assistant", "message": {"id": "msg_s", "model": "<synthetic>", "usage": {
            "input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0}}}
        self.assertEqual(usage.read_transcript(self.write_transcript(json.dumps(line) + "\n")), [])

    def test_cache_write_without_ttl_split_counts_as_5m(self):
        line = {"type": "assistant", "message": {"id": "msg_a", "model": "claude-haiku-5-5", "usage": {
            "input_tokens": 3, "cache_read_input_tokens": 7, "cache_creation_input_tokens": 900, "output_tokens": 11}}}
        rows = usage.read_transcript(self.write_transcript(json.dumps(line) + "\n"))
        self.assertEqual(rows, [{"model": "claude-haiku-5-5", "input": 3, "cacheRead": 7,
                                 "cacheWrite5m": 900, "cacheWrite1h": 0, "output": 11}])


class CostUsd(UsageCase):
    def test_cost_splits_cache_writes_by_ttl(self):
        row = {"model": "claude-opus-5-5", "input": 1_000_000, "cacheRead": 1_000_000,
               "cacheWrite5m": 1_000_000, "cacheWrite1h": 1_000_000, "output": 1_000_000}
        self.assertAlmostEqual(usage.cost_usd(row, self.pricing), 4.00 + 0.20 + 5.00 + 8.00 + 20.00)

    def test_unknown_model_has_no_cost(self):
        self.assertIsNone(usage.cost_usd(dict(ROW, model="claude-opus-9"), self.pricing))

    def test_model_id_with_date_suffix_uses_base_price(self):
        dated = usage.cost_usd(dict(ROW, model="claude-sonnet-5-5-20261101"), self.pricing)
        self.assertIsNotNone(dated)
        self.assertEqual(dated, usage.cost_usd(dict(ROW, model="claude-sonnet-5-5"), self.pricing))


if __name__ == "__main__":
    unittest.main()
