"""Relay steps shared by every worker kind: link count, handoff, WIP commit, fallback, progress, successor."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
import asf_config
from asf_hub import dispatch, relay
from asf_hub.store import Hub
from test_hub_dispatch import FakeRunner, FakeSpawner

ORCH = "acme-orch-claude"


def git(cwd: Path, *argv: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=a@example.com", "-c", "user.name=a", *argv],
                          check=True, capture_output=True, text=True, timeout=10).stdout.strip()


class RelayCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.tmp / "hub"), "ASF_MEMORY_DIR": str(self.tmp / "mem")})
        env.start()
        self.addCleanup(env.stop)
        self.hub = Hub(self.tmp / "hub" / "hub.db")
        self.addCleanup(self.hub.close)
        self.repo = self.tmp / "acme"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "root")
        self.root = self.tmp / "root"
        self.brief = self.root / "temp" / "plans" / "orchestrate" / "ABC-7" / "brief.md"
        self.brief.parent.mkdir(parents=True)
        self.brief.write_text("# ABC-7 add the export\n\nExport orders as CSV.\n", encoding="utf-8")
        self.orch = asf_config.orchestration_config({"orchestration": {}})
        self.hub.join(ORCH, "claude", "acme")
        which = patch.object(dispatch.shutil, "which", lambda cmd: f"/bin/{cmd}")
        which.start()
        self.addCleanup(which.stop)
        self.spawner = FakeSpawner()
        self.wrun = self.launch()

    def launch(self) -> dict:
        p = dispatch.plan(orchestrator=ORCH, tool="claude", repo=self.repo, key="ABC-7", brief=self.brief,
                          orch=self.orch, project_root=self.root, no_worktree=True)
        return dispatch.dispatch(self.hub, p, runner=FakeRunner(), spawner=self.spawner)

    def commit(self, name: str, text: str = "x\n") -> None:
        (self.repo / name).write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", f"ABC-7: {name}")

    def handoff(self, link: relay.Link, done: str) -> None:
        link.handoff.write_text(f"## Done\n{done}\n\n## Next\nmore\n", encoding="utf-8")
        self.hub.post(self.wrun["name"], "handoff written", to=ORCH, kind="done", ref=str(link.handoff))


class StepsTest(RelayCase):
    def test_link_number_follows_the_newest_handoff_of_the_ticket(self):
        self.assertEqual(relay.begin(self.hub, self.wrun).n, 1)
        (self.brief.parent / "handoff-1.md").write_text("## Done\n", encoding="utf-8")
        second = self.launch()
        link = relay.begin(self.hub, second)
        self.assertEqual(link.n, 2)
        self.assertEqual(link.handoff, self.brief.parent / "handoff-2.md")

    def test_wip_commit_only_when_dirty_with_the_exact_message(self):
        link = relay.begin(self.hub, self.wrun)
        self.assertIsNone(relay.wip_commit(link))
        (self.repo / "half.txt").write_text("half\n", encoding="utf-8")
        sha = relay.wip_commit(link)
        self.assertTrue(sha)
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s"), "ABC-7: WIP handoff 1")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_wip_commit_leaves_out_the_ticket_folder_inside_the_repository(self):
        self.brief = self.repo / "temp" / "plans" / "orchestrate" / "ABC-7" / "brief.md"
        self.brief.parent.mkdir(parents=True)
        self.brief.write_text("# ABC-7\n", encoding="utf-8")
        self.root = self.repo
        run = self.launch()
        link = relay.begin(self.hub, run)
        link.handoff.write_text("## Done\n", encoding="utf-8")
        (self.repo / "work.txt").write_text("w\n", encoding="utf-8")
        relay.wip_commit(link)
        committed = git(self.repo, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(committed, ["work.txt"])

    def test_handoff_done_needs_the_handoff_ref_after_the_link_started(self):
        self.hub.post(self.wrun["name"], "old", to=ORCH, kind="done", ref=str(self.brief.parent / "handoff-1.md"))
        link = relay.begin(self.hub, self.wrun)
        self.assertFalse(relay.handoff_done(self.hub, link))
        self.hub.post(self.wrun["name"], "task done", to=ORCH, kind="done", ref="ABC-7")
        self.assertFalse(relay.handoff_done(self.hub, link))
        self.handoff(link, "- export")
        self.assertTrue(relay.handoff_done(self.hub, link))

    def test_fallback_handoff_lists_commits_status_and_log_tail(self):
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        (self.repo / "wip.txt").write_text("w\n", encoding="utf-8")
        self.hub.post(self.wrun["name"], "writing the exporter", to=ORCH, kind="update")
        log = self.tmp / "run.log"
        log.write_text("\n".join(f"line {i}" for i in range(100)) + "\n", encoding="utf-8")
        relay.fallback_handoff(self.hub, link, log)
        text = link.handoff.read_text(encoding="utf-8")
        for part in ("## Done", "ABC-7: export.py", "## In progress", "wip.txt", "writing the exporter",
                     "line 99", "## Next"):
            self.assertIn(part, text)
        self.assertNotIn("line 50\n", text)

    def test_progress_counts_real_commits_report_changes_and_a_new_done(self):
        link = relay.begin(self.hub, self.wrun)
        self.assertFalse(relay.progressed(link, None))
        (self.repo / "half.txt").write_text("half\n", encoding="utf-8")
        relay.wip_commit(link)
        self.assertFalse(relay.progressed(link, None))
        self.commit("export.py")
        self.assertTrue(relay.progressed(link, None))
        link2 = relay.begin(self.hub, self.wrun)
        previous = self.brief.parent / "handoff-0.md"
        previous.write_text("## Done\n- export\n", encoding="utf-8")
        link2.handoff.write_text("## Done\n- export\n", encoding="utf-8")
        self.assertFalse(relay.progressed(link2, previous))
        link2.handoff.write_text("## Done\n- export\n- tests\n", encoding="utf-8")
        self.assertTrue(relay.progressed(link2, previous))


class FinishTest(RelayCase):
    def test_finish_dispatches_the_successor_in_the_same_worktree_with_the_relay_brief(self):
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        self.handoff(link, "- export")
        out = relay.finish(self.hub, link, self.orch, self.spawner, 0.71)
        self.assertEqual(out["state"], "relayed")
        new = out["run"]
        self.assertEqual((new["name"], new["key"], new["cwd"], new["card"]),
                         (self.wrun["name"], self.wrun["key"], self.wrun["cwd"], "ABC-7"))
        self.assertEqual(len(self.spawner.calls), 2)
        brief = self.brief.parent / "brief-r2.md"
        text = brief.read_text(encoding="utf-8")
        self.assertIn("Export orders as CSV.", text)
        self.assertIn("## Relay", text)
        self.assertIn(str(link.handoff), text)
        self.assertIn(str(brief), new["argv"])
        events = [m for m in self.hub.read(ORCH)["messages"] if m["kind"] == "event"]
        self.assertTrue(events[-1]["text"].startswith("relay 1 → 2: context 71%"))

    def test_two_links_without_progress_block_the_worker(self):
        link1 = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        self.handoff(link1, "- export")
        second = relay.finish(self.hub, link1, self.orch, self.spawner, 0.7)["run"]
        link2 = relay.begin(self.hub, second)
        self.handoff(link2, "- export")
        out = relay.finish(self.hub, link2, self.orch, self.spawner, 0.7)
        self.assertEqual(out["state"], "blocked")
        self.assertIn("no progress", out["reason"])
        self.assertEqual(len(self.spawner.calls), 2)
        status = self.hub.session(self.wrun["name"])
        self.assertEqual(status["state"], "blocked")
        self.assertTrue(status["status"].startswith("relay stopped:"))

    def test_a_stopped_relay_reaches_the_orchestrators_running_turn(self):
        from asf_hub import deliver
        orch = asf_config.orchestration_config({"orchestration": {"relay": {"max": 1}}})
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        self.handoff(link, "- export")
        relay.finish(self.hub, link, orch, self.spawner, 0.7)
        out = deliver.hook_output("PostToolUse", {}, self.hub, ORCH)
        self.assertIn("relay stopped", out["hookSpecificOutput"]["additionalContext"])

    def test_the_link_limit_blocks(self):
        orch = asf_config.orchestration_config({"orchestration": {"relay": {"max": 1}}})
        link = relay.begin(self.hub, self.wrun)
        self.commit("export.py")
        self.handoff(link, "- export")
        out = relay.finish(self.hub, link, orch, self.spawner, 0.7)
        self.assertEqual(out["state"], "blocked")
        self.assertIn("link limit 1", out["reason"])

    def test_a_stopped_run_gets_no_successor(self):
        link = relay.begin(self.hub, self.wrun)
        self.hub.db.execute("UPDATE runs SET state = 'stopped' WHERE id = ?", (self.wrun["id"],))
        self.assertEqual(relay.finish(self.hub, link, self.orch, self.spawner, 0.7)["state"], "stopped")
        self.assertEqual(len(self.spawner.calls), 1)

    def test_successor_brief_carries_memory_when_recall_finds_some(self):
        link = relay.begin(self.hub, self.wrun)
        brief = relay.successor_brief(link, self.brief, "[m:3] Export needs the orders view (agent, 2026-12-21)")
        self.assertIn("## Memory\n[m:3] Export needs the orders view", brief.read_text(encoding="utf-8"))
        bare = relay.successor_brief(link, self.brief, "")
        self.assertNotIn("## Memory", bare.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
