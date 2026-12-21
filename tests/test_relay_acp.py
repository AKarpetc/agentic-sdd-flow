"""Antigravity worker relay: cancel at the threshold, the handoff prompt in the same session, a successor."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
import asf_config
from asf_hub import acp, dispatch
from test_hub_dispatch import FakeSpawner
from test_relay_steps import RelayCase

AGENT = Path(__file__).resolve().parent / "fixtures" / "fake_acp_agent.py"
RELAY = {"at": 0.7, "prompt": "write the handoff to /x/handoff-1.md", "timeout": 5}


class AcpRelayTest(RelayCase):
    def scenario(self, **kw) -> Path:
        self.record = self.tmp / "record.jsonl"
        path = self.tmp / "scenario.json"
        path.write_text(json.dumps({"record": str(self.record), **kw}), encoding="utf-8")
        return path

    def received(self) -> list[dict]:
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def drive(self, scenario: Path, relay: dict | None) -> int:
        launch = acp.split_argv([sys.executable, str(AGENT), "-p", "do the task"])
        env = dict(os.environ, FAKE_ACP_SCENARIO=str(scenario))
        log_path = self.tmp / "run.log"
        with open(log_path, "a", encoding="utf-8") as log:
            proc = subprocess.Popen(launch.launch, cwd=self.repo, env=env, stderr=log, **acp.PIPES)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            return acp.drive(self.hub, self.wrun, proc, launch, log, poll=0.05, relay=relay)

    def test_crossing_the_threshold_cancels_and_prompts_the_handoff_in_the_same_session(self):
        code = self.drive(self.scenario(usage=[200, 800], wait_cancel=True, session="s-7"), RELAY)
        self.assertEqual(code, acp.RELAYED)
        methods = [m.get("method") for m in self.received()]
        self.assertIn("session/cancel", methods)
        prompts = [m["params"] for m in self.received() if m.get("method") == "session/prompt"]
        self.assertEqual(len(prompts), 2)
        self.assertEqual(prompts[1]["sessionId"], "s-7")
        self.assertEqual(prompts[1]["prompt"][0]["text"], RELAY["prompt"])

    def test_below_the_threshold_the_turn_ends_as_today(self):
        code = self.drive(self.scenario(usage=[200, 300]), RELAY)
        self.assertEqual(code, 0)
        self.assertNotIn("session/cancel", [m.get("method") for m in self.received()])

    def test_supervise_relays_an_antigravity_worker_to_a_successor(self):
        p = dispatch.plan(orchestrator=self.wrun["orchestrator"], tool="antigravity", repo=self.repo, key="ABC-8",
                          brief=self.brief, orch=self.orch, project_root=self.root, no_worktree=True)
        run = dispatch.dispatch(self.hub, p, spawner=FakeSpawner())
        self.commit("export.py")
        scenario = self.scenario(usage=[900], wait_cancel=True, session="0a1b2c3d-4444-5555-6666")
        orch = asf_config.orchestration_config({"orchestration": {"relay": {"at": 0.7, "handoffTimeout": "5s"}}})
        successors = FakeSpawner(pid=6161)
        argv = [sys.executable, str(AGENT), "-p", "do the task"]
        original = os.environ.copy()
        os.environ.update({"FAKE_ACP_SCENARIO": str(scenario)})
        try:
            cli_turns: list = []
            code = dispatch.supervise(self.hub, run["id"], argv=argv, orch=orch, spawner=successors, poll=0.05,
                                      relay_argv=lambda *a: cli_turns.append(a) or [sys.executable, "-c", "pass"])
        finally:
            os.environ.clear()
            os.environ.update(original)
        self.assertEqual(code, 0)
        self.assertEqual(cli_turns, [], "the ACP handoff turn is the only one for an Antigravity worker")
        self.assertEqual(len(successors.calls), 1)
        self.assertEqual(dispatch.run_row(self.hub, run["id"])["exit_code"], 0)
        handoff = self.brief.parent.parent / "ABC-8" / "handoff-1.md"
        self.assertTrue(handoff.exists())


if __name__ == "__main__":
    import unittest
    unittest.main()
