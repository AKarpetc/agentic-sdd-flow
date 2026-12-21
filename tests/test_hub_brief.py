"""Hub brief: one short summary of who needs the owner, who works, failed runs and locks."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import brief, cli, mcp
from asf_hub.store import Hub

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, at: datetime = T0):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def tick(self, **kw) -> None:
        self.at += timedelta(**kw)


class BriefTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = Clock()
        self.hub = Hub(self.dir / "hub.db", clock=self.clock)
        self.addCleanup(self.hub.close)

    def session(self, name: str, state: str, status: str | None = None, task: str | None = None) -> None:
        self.hub.join(name, "claude", task=task)
        self.hub.set_status(name, state=state, status=status)

    def run_row(self, name: str, state: str, exit_code: int | None = None, ended_min_ago: int | None = None,
                pid: int | None = None) -> None:
        ended = None if ended_min_ago is None else (self.clock() - timedelta(minutes=ended_min_ago)).isoformat()
        self.hub.db.execute(
            "INSERT INTO runs (name, tool, orchestrator, card, cwd, argv, state, pid, exit_code, started_at, ended_at) "
            "VALUES (?, 'claude', 'orch', 'PROJ-1', '/tmp', '[]', ?, ?, ?, ?, ?)",
            (name, state, pid, exit_code, (self.clock() - timedelta(hours=1)).isoformat(), ended))

    def test_sessions_that_need_the_owner_come_first_with_their_reason(self):
        self.session("w1", "blocked", "Claude needs your permission to use Bash", task="PROJ-1")
        self.session("w2", "waiting", "Which branch?")
        self.session("w3", "working")
        data = brief.collect(self.hub)
        self.assertEqual([(s["name"], s["state"], s["status"]) for s in data["attention"]],
                         [("w1", "blocked", "Claude needs your permission to use Bash"),
                          ("w2", "waiting", "Which branch?")])
        self.assertEqual([s["name"] for s in data["working"]], ["w3"])

    def test_a_working_session_quiet_for_ten_minutes_is_marked_silent(self):
        self.session("w1", "working")
        self.clock.tick(minutes=11)
        self.session("w2", "working")
        data = brief.collect(self.hub)
        self.assertEqual({s["name"]: s["silent"] for s in data["working"]}, {"w1": True, "w2": False})

    def test_done_and_lost_sessions_are_only_counted(self):
        self.session("old", "idle")
        self.clock.tick(hours=3)
        self.session("w1", "done")
        self.session("w2", "idle")
        data = brief.collect(self.hub)
        self.assertEqual((data["counts"], data["hidden"]), ({"idle": 1}, 2))

    def test_runs_that_failed_in_the_last_day_are_listed_and_live_ones_counted(self):
        self.run_row("w1", "running", pid=os.getpid())
        self.run_row("w2", "failed", exit_code=1, ended_min_ago=30)
        self.run_row("w3", "failed", exit_code=1, ended_min_ago=25 * 60)
        self.run_row("w4", "done", exit_code=0, ended_min_ago=5)
        data = brief.collect(self.hub)
        self.assertEqual(data["runs_alive"], 1)
        self.assertEqual([(r["name"], r["state"], r["exit_code"]) for r in data["failed_runs"]], [("w2", "failed", 1)])

    def test_the_text_fits_a_phone_screen_for_twenty_sessions(self):
        for i in range(20):
            self.session(f"ecom-{i}-worker-claude", "blocked" if i % 2 else "working",
                         "Claude needs your permission to use Bash: " + "x" * 300, task=f"ECOM-{i} build")
        for i in range(5):
            self.hub.claim(f"ecom-{i}-worker-claude", f"ticket:ECOM-{i}")
        text = "\n".join(brief.lines(brief.collect(self.hub)))
        self.assertLessEqual(len(text), brief.MAX_CHARS)
        self.assertIn("10 blocked", text)
        self.assertIn("5 locks", text)
        self.assertIn("more", text)

    def test_an_empty_hub_says_so_in_one_line(self):
        self.assertEqual(brief.lines(brief.collect(self.hub)), ["no active sessions"])


class BriefSurfacesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        hub = Hub()
        hub.join("w1", "claude")
        hub.set_status("w1", state="blocked", status="needs permission")
        hub.close()

    def test_the_cli_prints_the_brief_and_its_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["brief"]), 0)
        self.assertIn("w1 blocked", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["brief", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["attention"][0]["name"], "w1")

    def test_the_mcp_tool_returns_the_same_text(self):
        self.assertIn("hub_brief", {t["name"] for t in mcp.TOOLS})
        server = mcp.Server(default_name=None)
        self.addCleanup(server.close)
        self.assertIn("w1 blocked", server.call_tool("hub_brief", {}))


if __name__ == "__main__":
    unittest.main()
