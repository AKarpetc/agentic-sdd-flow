import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _paths
import usage

SCRIPT = os.path.join(_paths.CORE_SCRIPTS, "agent-pulse.py")
pulse = _paths.load_module("agent_pulse", SCRIPT)
USAGE_FIXTURES = os.path.join(_paths.REPO_ROOT, "tests", "fixtures", "usage")
EXPECTED_MODEL = "claude-opus-5-5"


def fixture(name):
    return os.path.join(USAGE_FIXTURES, name)


def stop_payload(transcript=None, agent="a1", **extra):
    payload = {"hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": agent,
               "agent_type": "asf-dotnet:dotnet-implementer"}
    if transcript is not None:
        payload["agent_transcript_path"] = transcript
    payload.update(extra)
    return payload


class PulseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "pulse")
        self.usage_dir = os.path.join(self._tmp.name, "usage")
        patch = mock.patch.dict(os.environ, {"ASF_PULSE_DIR": self.dir, "ASF_USAGE_DIR": self.usage_dir})
        patch.start()
        self.addCleanup(patch.stop)

    def note(self, payload, raw=None):
        proc = subprocess.run([sys.executable, SCRIPT, "note"], input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, env=dict(os.environ), timeout=60)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)

    def render(self, session="s1"):
        proc = subprocess.run([sys.executable, SCRIPT, "render"], input=json.dumps({"session_id": session}),
                              capture_output=True, text=True, env=dict(os.environ), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def state(self, session="s1"):
        with open(os.path.join(self.dir, session + ".json"), encoding="utf-8") as handle:
            return json.load(handle)["agents"]

    def usage_lines(self, session="s1"):
        with open(os.path.join(self.usage_dir, session + ".jsonl"), encoding="utf-8") as handle:
            return [json.loads(line) for line in handle]

    def event(self, name, agent="a1", agent_type="asf-dotnet:tests-writer", **extra):
        payload = {"hook_event_name": name, "session_id": "s1", "agent_id": agent, "agent_type": agent_type}
        payload.update(extra)
        return payload


class Recording(PulseCase):
    def test_main_session_calls_leave_no_trace(self):
        self.note({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertFalse(os.path.exists(self.dir) and os.listdir(self.dir))
        self.assertEqual(self.render(), "")

    def test_subagent_lifecycle_is_recorded(self):
        self.note(self.event("SubagentStart"))
        self.note(self.event("PreToolUse", tool_name="Read", tool_input={"file_path": "/repo/src/OrderService.cs"}))
        self.note(self.event("PreToolUse", tool_name="Bash", tool_input={"command": "dotnet test --no-build", "description": "Run the tests"}))
        entry = self.state()["a1"]
        self.assertEqual(entry["type"], "tests-writer")
        self.assertEqual(entry["status"], "running")
        self.assertEqual(entry["tools"], 2)
        self.assertEqual(entry["action"], "Bash Run the tests")
        self.note(self.event("SubagentStop"))
        entry = self.state()["a1"]
        self.assertEqual((entry["status"], entry["action"]), ("done", "done"))

    def test_two_agents_share_one_file(self):
        self.note(self.event("SubagentStart", agent="a1"))
        self.note(self.event("SubagentStart", agent="a2", agent_type="asf-dotnet:code-reviewer"))
        self.note(self.event("PreToolUse", agent="a2", agent_type="asf-dotnet:code-reviewer", tool_name="Grep", tool_input={"pattern": "IOptions<"}))
        agents = self.state()
        self.assertEqual({a["type"] for a in agents.values()}, {"tests-writer", "code-reviewer"})
        self.assertEqual(agents["a2"]["action"], "Grep IOptions<")

    def test_garbage_input_is_ignored(self):
        self.note(None, raw="not json")
        self.assertFalse(os.path.exists(self.dir) and os.listdir(self.dir))


class Rendering(PulseCase):
    def test_running_agents_show_type_elapsed_action_and_count(self):
        self.note(self.event("SubagentStart"))
        self.note(self.event("PreToolUse", tool_name="Edit", tool_input={"file_path": "/repo/tests/OrderServiceTests.cs"}))
        line = self.render()
        self.assertIn("⟳ tests-writer 0m", line)
        self.assertIn("· Edit OrderServiceTests.cs (1)", line)

    def test_finished_agents_fade_out(self):
        self.note(self.event("SubagentStart"))
        self.note(self.event("SubagentStop"))
        self.assertIn("✓ tests-writer", self.render())
        path = os.path.join(self.dir, "s1.json")
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        state["agents"]["a1"]["last"] -= pulse.DONE_VISIBLE_SECONDS + 5
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        self.assertEqual(self.render(), "")

    def test_unknown_session_renders_nothing(self):
        self.assertEqual(self.render("nope"), "")

    def test_two_running_agents_are_separated(self):
        self.note(self.event("SubagentStart", agent="a1"))
        self.note(self.event("SubagentStart", agent="a2", agent_type="asf-dotnet:code-reviewer"))
        line = self.render()
        self.assertIn("  |  ", line)
        self.assertLess(line.index("tests-writer"), line.index("code-reviewer"))


class UsageJournal(PulseCase):
    def test_subagent_stop_appends_one_usage_line(self):
        self.note(stop_payload(transcript=fixture("subagent-transcript.jsonl")))
        lines = self.usage_lines("s1")
        self.assertEqual([(l["agentId"], l["status"], l["models"][0]["model"]) for l in lines],
                         [("a1", "measured", EXPECTED_MODEL)])

    def test_usage_line_carries_tokens_cost_and_agent(self):
        self.note(stop_payload(transcript=fixture("subagent-transcript.jsonl")))
        line = self.usage_lines("s1")[0]
        expected_cost = usage.cost_usd(usage.read_transcript(fixture("subagent-transcript.jsonl"))[0], usage.load_pricing())
        self.assertEqual((line["session"], line["runId"], line["agentType"]), ("s1", None, "dotnet-implementer"))
        self.assertEqual(line["models"][0]["output"], 2428)
        self.assertAlmostEqual(line["models"][0]["costUsd"], expected_cost)
        self.assertIsInstance(line["finishedAt"], float)

    def test_missing_transcript_is_recorded_as_not_measured(self):
        self.note(stop_payload(transcript="/nonexistent.jsonl"))
        line = self.usage_lines("s1")[0]
        self.assertEqual((line["status"], line["models"]), ("not measured", []))
        self.assertIn("/nonexistent.jsonl", line["reason"])

    def write_transcript(self, text):
        path = os.path.join(self._tmp.name, "agent-transcript.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def assert_not_measured(self, transcript, reason=None):
        self.note(stop_payload(transcript=transcript))
        line = self.usage_lines("s1")[0]
        self.assertEqual((line["status"], line["models"]), ("not measured", []))
        if reason is not None:
            self.assertEqual(line["reason"], reason)
        self.assertIsNone(self.state()["a1"]["usage"])

    def test_empty_transcript_is_recorded_as_not_measured(self):
        self.assert_not_measured(self.write_transcript(""), reason="no usage rows")

    def test_transcript_cut_inside_its_only_line_is_recorded_as_not_measured(self):
        with open(fixture("subagent-transcript.jsonl"), encoding="utf-8") as handle:
            first = handle.readline()
        self.assert_not_measured(self.write_transcript(first[:len(first) // 2]), reason="no usage rows")

    def test_transcript_cut_after_good_lines_is_measured_from_them(self):
        with open(fixture("subagent-transcript.jsonl"), encoding="utf-8") as handle:
            text = handle.read()
        cut = '{"type": "assistant", "message": {"id": "msg_cut", "model": "claude-opus-5-5", "usage": {"input_tok'
        self.note(stop_payload(transcript=self.write_transcript(text + cut)))
        line = self.usage_lines("s1")[0]
        self.assertEqual((line["status"], line["models"][0]["output"]), ("measured", 2428))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a mode-000 file")
    def test_unreadable_transcript_is_recorded_as_not_measured(self):
        with open(fixture("subagent-transcript.jsonl"), encoding="utf-8") as handle:
            path = self.write_transcript(handle.read())
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        self.assert_not_measured(path)
        self.assertIn("PermissionError", self.usage_lines("s1")[0]["reason"])

    def test_transcript_path_is_derived_when_the_payload_has_none(self):
        project = os.path.join(self._tmp.name, "projects", "p")
        subagents = os.path.join(project, "s1", "subagents")
        os.makedirs(subagents)
        shutil.copy(fixture("subagent-transcript.jsonl"), os.path.join(subagents, "agent-a1.jsonl"))
        self.note(stop_payload(transcript_path=os.path.join(project, "s1.jsonl")))
        line = self.usage_lines("s1")[0]
        self.assertEqual((line["status"], line["models"][0]["model"]), ("measured", EXPECTED_MODEL))

    def test_run_id_comes_from_the_active_pack_in_cwd(self):
        pack_dir = os.path.join(self._tmp.name, "repo", ".superpowers", "sdd")
        os.makedirs(pack_dir)
        with open(os.path.join(pack_dir, "active-pack.json"), "w", encoding="utf-8") as handle:
            json.dump({"runId": "run-7"}, handle)
        self.note(stop_payload(transcript=fixture("subagent-transcript.jsonl"), cwd=os.path.join(self._tmp.name, "repo")))
        self.assertEqual(self.usage_lines("s1")[0]["runId"], "run-7")

    def test_pulse_entry_carries_the_cost_or_null(self):
        self.note(stop_payload(transcript=fixture("subagent-transcript.jsonl")))
        self.note(stop_payload(transcript="/nonexistent.jsonl", agent="a2"))
        agents = self.state()
        self.assertGreater(agents["a1"]["usage"], 0)
        self.assertIsNone(agents["a2"]["usage"])

    def test_unwritable_journal_still_marks_the_agent_finished(self):
        blocker = os.path.join(self._tmp.name, "not-a-dir")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        self.note(self.event("SubagentStart"))
        with mock.patch.dict(os.environ, {"ASF_USAGE_DIR": blocker}):
            self.note(stop_payload(transcript=fixture("subagent-transcript.jsonl")))
        entry = self.state()["a1"]
        self.assertEqual((entry["status"], entry["usage"]), ("done", None))

    def test_parallel_stops_write_whole_lines(self):
        procs = [subprocess.Popen([sys.executable, SCRIPT, "note"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=dict(os.environ))
                 for _ in range(8)]
        for number, proc in enumerate(procs):
            proc.stdin.write(json.dumps(stop_payload(transcript=fixture("subagent-transcript.jsonl"), agent="a%d" % number)))
            proc.stdin.close()
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 0, proc.stderr.read())
            proc.stdout.close()
            proc.stderr.close()
        lines = self.usage_lines("s1")
        self.assertEqual(sorted(l["agentId"] for l in lines), ["a%d" % n for n in range(8)])

    def test_pre_tool_use_writes_no_usage(self):
        self.note({"session_id": "s1", "agent_id": "a1", "hook_event_name": "PreToolUse", "tool_name": "Read"})
        self.assertFalse(os.path.exists(os.path.join(self.usage_dir, "s1.jsonl")))


class Summaries(unittest.TestCase):
    def test_short_true_phrases(self):
        cases = [
            ("Bash", {"command": "dotnet build\nmore", "description": "Build the solution"}, "Bash Build the solution"),
            ("Bash", {"command": "git status --short"}, "Bash git status --short"),
            ("Write", {"file_path": "/a/b/Probe.cs"}, "Write Probe.cs"),
            ("Glob", {"pattern": "**/*.csproj"}, "Glob **/*.csproj"),
            ("Agent", {"subagent_type": "agentic-sdd-flow:findings-verifier"}, "Agent agentic-sdd-flow:findings-verifier"),
            ("Skill", {"skill": "dotnet-code-review"}, "Skill dotnet-code-review"),
            ("mcp__cwm-roslyn-navigator__find_symbol", {"query": "OrderService"}, "find_symbol OrderService"),
            (None, {}, "?"),
        ]
        for tool, tool_input, expected in cases:
            with self.subTest(tool=tool):
                self.assertEqual(pulse.summarise(tool, tool_input), expected)

    def test_long_phrases_are_truncated(self):
        text = pulse.summarise("Bash", {"command": "x" * 200})
        self.assertEqual(len(text), pulse.ACTION_WIDTH)
        self.assertTrue(text.endswith("…"))

    def test_elapsed_formats(self):
        self.assertEqual(pulse.elapsed(0), "0m00s")
        self.assertEqual(pulse.elapsed(130), "2m10s")
        self.assertEqual(pulse.elapsed(3 * 3600 + 5 * 60), "3h05m")


if __name__ == "__main__":
    unittest.main()
