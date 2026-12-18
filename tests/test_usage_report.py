import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import _paths

REPORT = os.path.join(_paths.CORE_BIN, "usage-report.py")
report = _paths.load_module("usage_report", REPORT)

_ids = iter(range(1, 10_000))


def rec(model="claude-sonnet-5-5", input=0, cacheRead=0, cacheWrite=0, output=0, cost=0.0,
        status="measured", agent_id=None, agent_type="implementer", run_id=None, finished_at=0.0):
    """One journal line as `record_usage` writes it: a single model row on a measured agent."""
    record = {"session": "s1", "runId": run_id, "agentId": agent_id or "a%d" % next(_ids),
              "agentType": agent_type, "finishedAt": finished_at, "status": status, "models": []}
    if status == "measured":
        record["models"] = [{"model": model, "input": input, "cacheRead": cacheRead, "cacheWrite5m": cacheWrite,
                             "cacheWrite1h": 0, "output": output, "costUsd": cost}]
    else:
        record["reason"] = "no usage rows"
    return record


class Summarise(unittest.TestCase):
    def test_cache_share_counts_reads_against_all_input(self):
        s = report.summarise([rec(input=100, cacheRead=800, cacheWrite=100)])
        self.assertAlmostEqual(s["cacheShare"], 0.8)

    def test_not_measured_agents_are_counted_but_not_as_zero_cost(self):
        s = report.summarise([rec(cost=1.0), rec(status="not measured")])
        self.assertEqual((s["agents"], s["measured"], s["notMeasured"]), (2, 1, 1))

    def test_unknown_model_is_named(self):
        s = report.summarise([rec(model="claude-opus-9", cost=None)])
        self.assertEqual(s["unknownModels"], ["claude-opus-9"])
        self.assertNotIn("claude-opus-9", s["costByModel"])

    def test_repeated_stop_for_one_agent_counts_once_and_the_last_line_wins(self):
        s = report.summarise([rec(agent_id="x", input=10, cost=1.0), rec(agent_id="x", input=30, cost=3.0)])
        self.assertEqual((s["agents"], s["tokens"]["input"], s["costByModel"]), (1, 30, {"claude-sonnet-5-5": 3.0}))

    def test_tokens_and_cost_are_summed_per_model(self):
        s = report.summarise([rec(input=1, cacheRead=2, cacheWrite=3, output=4, cost=0.5),
                              rec(input=10, cacheRead=20, cacheWrite=30, output=40, cost=1.5),
                              rec(model="claude-opus-5-5", output=6, cost=2.0)])
        self.assertEqual(s["tokens"], {"input": 11, "cacheRead": 22, "cacheWrite": 33, "output": 50})
        self.assertEqual(s["costByModel"], {"claude-opus-5-5": 2.0, "claude-sonnet-5-5": 2.0})

    def test_top_lists_five_most_expensive_agents(self):
        s = report.summarise([rec(agent_id="c%d" % n, cost=float(n)) for n in range(7)])
        self.assertEqual([entry["agentId"] for entry in s["top"]], ["c6", "c5", "c4", "c3", "c2"])
        self.assertEqual(s["top"][0], {"agentId": "c6", "agentType": "implementer", "costUsd": 6.0})

    def test_empty_input_has_zero_cache_share(self):
        self.assertEqual(report.summarise([rec(status="not measured")])["cacheShare"], 0.0)

    def test_headline_has_no_cost_when_no_agent_was_measured(self):
        s = report.summarise([rec(status="not measured"), rec(status="not measured")])
        self.assertEqual(report.headline(s), "Agents: 2 (0 measured, 2 not measured) · cache 0% of input · n/a")

    def test_wrongly_shaped_records_count_as_not_measured(self):
        good = rec(input=10, cost=1.0)
        models_not_a_list = dict(rec(), models={"model": "claude-sonnet-5-5"})
        row_not_a_dict = dict(rec(), models=["claude-sonnet-5-5"])
        token_not_an_int = rec()
        token_not_an_int["models"][0]["input"] = "many"
        cost_not_a_number = rec()
        cost_not_a_number["models"][0]["costUsd"] = "free"
        s = report.summarise([good, models_not_a_list, row_not_a_dict, token_not_an_int, cost_not_a_number])
        self.assertEqual((s["agents"], s["measured"], s["notMeasured"]), (5, 1, 4))
        self.assertEqual((s["tokens"]["input"], s["costByModel"]), (10, {"claude-sonnet-5-5": 1.0}))
        self.assertEqual([entry["agentId"] for entry in s["top"]], [good["agentId"]])


class Cli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.journal("s1", [rec(input=100, cacheRead=800, cacheWrite=100, cost=1.25, run_id="r1"),
                            rec(cost=0.5, run_id="r1"), rec(cost=0.25)])

    def journal(self, session, records, mtime=None):
        path = os.path.join(self.dir, session + ".jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(record) + "\n" for record in records))
        if mtime is not None:
            os.utime(path, (mtime, mtime))

    def run_cli_raw(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "ASF_USAGE_DIR"}
        return subprocess.run([sys.executable, REPORT, "--usage-dir", self.dir, *args],
                              capture_output=True, text=True, env=env, timeout=60)

    def run_cli(self, *args):
        proc = self.run_cli_raw(*args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_line_format_is_one_line(self):
        out = self.run_cli("--session", "s1", "--format", "line")
        self.assertEqual(out, "Agents: 3 (3 measured) · cache 80% of input · $2.00 · session s1"
                              " · last finished 1970-01-01T00:00:00Z\n")

    def test_line_format_names_the_session_and_the_finish_time_of_its_newest_record(self):
        self.journal("s5", [rec(cost=1.0, finished_at=1797606338.4), rec(cost=1.0, finished_at=1797600000.0)])
        out = self.run_cli("--session", "s5", "--format", "line")
        self.assertTrue(out.endswith(" · session s5 · last finished 2026-12-18T15:05:38Z\n"), out)

    def test_line_format_names_not_measured_agents_and_unpriced_models(self):
        self.journal("s2", [rec(cost=1.0), rec(status="not measured"), rec(model="claude-opus-9", cost=None)])
        out = self.run_cli("--session", "s2", "--format", "line")
        self.assertEqual(out, "Agents: 3 (2 measured, 1 not measured) · cache 0% of input · $1.00"
                              " + unpriced: claude-opus-9 · session s2 · last finished 1970-01-01T00:00:00Z\n")

    def test_missing_session_exits_nonzero_with_message(self):
        proc = self.run_cli_raw("--session", "nope")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no usage journal", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_latest_reads_the_newest_journal(self):
        now = time.time()
        self.journal("old", [rec(cost=9.0)], mtime=now - 100)
        self.journal("new", [rec(cost=4.0)], mtime=now + 100)
        out = self.run_cli("--latest", "--format", "line")
        self.assertEqual(out, "Agents: 1 (1 measured) · cache 0% of input · $4.00 · session new"
                              " · last finished 1970-01-01T00:00:00Z\n")

    def test_run_collects_its_records_from_every_journal(self):
        self.journal("s3", [rec(cost=2.0, run_id="r1"), rec(cost=8.0, run_id="r2")])
        summary = json.loads(self.run_cli("--run", "r1", "--format", "json"))
        self.assertEqual((summary["agents"], round(sum(summary["costByModel"].values()), 2)), (3, 3.75))

    def test_unknown_run_exits_nonzero_with_message(self):
        proc = self.run_cli_raw("--run", "nope")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no usage journal", proc.stderr)

    def test_unknown_run_names_active_pack_as_the_source_of_run_ids(self):
        proc = self.run_cli_raw("--run", "nope")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(".superpowers/sdd/active-pack.json", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_truncated_journal_line_is_skipped(self):
        with open(os.path.join(self.dir, "s1.jsonl"), "a", encoding="utf-8") as handle:
            handle.write('{"agentId": "half", "sta')
        self.assertIn("Agents: 3 ", self.run_cli("--session", "s1", "--format", "line"))

    def test_markdown_lists_cost_by_model_and_top_agents(self):
        self.journal("s4", [rec(cost=1.0, agent_type="code-reviewer"), rec(model="claude-opus-9", cost=None)])
        out = self.run_cli("--session", "s4")
        self.assertIn("| claude-sonnet-5-5 | $1.00 |", out)
        self.assertIn("| claude-opus-9 | unpriced |", out)
        self.assertIn("code-reviewer", out)


if __name__ == "__main__":
    unittest.main()
