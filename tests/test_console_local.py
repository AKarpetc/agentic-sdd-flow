"""asf-console: the state of this machine's workers and the owner's actions on them."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from _console_net import Computer, git, origin
from asf_console.hosts import HostConfig
from asf_console.local import LocalHost
from asf_hub import dispatch, permits
from asf_hub.resources import GB, NoRoom, Snapshot
from asf_hub.store import Hub, HubError
from test_hub_dispatch import ORCH, WORKER, Base as HubBase, FakeRunner, FakeSpawner


class Base(HubBase):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "claude")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        self.set_config({"orchestration": {}})
        self.spawner = FakeSpawner(pid=os.getpid())
        self.snap = Snapshot(total=32 * GB, available=24 * GB, cpus=12, load=1.0, boot=None)
        self.host = LocalHost(HostConfig("mac", {"acme": self.repo}, tools=("claude",)),
                              hub_factory=lambda: Hub(self.tmp / "hub" / "hub.db", clock=self.clock),
                              runner=FakeRunner(), spawner=self.spawner, probe=lambda: self.snap)

    def set_config(self, config: dict) -> None:
        path = self.repo.parent / ".claude" / "agentic-sdd-flow.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(config), encoding="utf-8")

    def launch(self, key: str = "ABC-7") -> dict:
        return dispatch.dispatch(self.hub, self.plan(key=key, no_worktree=True), runner=FakeRunner(),
                                 spawner=self.spawner)

    def running(self, key: str = "ABC-7") -> dict:
        run = self.launch(key)
        self.hub.db.execute("UPDATE runs SET state = 'running', pid = ? WHERE id = ?", (os.getpid(), run["id"]))
        self.hub.set_status(run["name"], "working", "editing orders.py")
        return run

    def end(self, run: dict, state: str = "exited", code: int = 0) -> None:
        self.hub.db.execute("UPDATE runs SET state = ?, exit_code = ?, ended_at = ?, conversation = 'c-12345678' "
                            "WHERE id = ?", (state, code, self.hub._now(), run["id"]))

    def row(self, name: str = WORKER, **kw) -> dict:
        return next(w for w in self.host.state(**kw)["workers"] if w["name"] == name)


class StateTest(Base):
    def test_a_starting_and_a_working_worker(self):
        run = self.launch()
        self.assertEqual(self.row()["state"], "starting")
        self.hub.db.execute("UPDATE runs SET state = 'running', pid = ? WHERE id = ?", (os.getpid(), run["id"]))
        self.hub.set_status(WORKER, "working", "editing orders.py")
        row = self.row()
        self.assertEqual({k: row[k] for k in ("host", "tool", "card", "project", "state", "text", "orchestrator")},
                         {"host": "mac", "tool": "claude", "card": "ABC-7", "project": "acme", "state": "working",
                          "text": "editing orders.py", "orchestrator": ORCH})

    def test_an_open_question_waits_until_it_is_answered(self):
        self.running()
        self.clock.tick(minutes=1)
        self.hub.post(WORKER, "Which size?", to=ORCH, kind="question")
        self.assertEqual((self.row()["state"], self.row()["text"]), ("waiting", "Which size?"))
        self.clock.tick(minutes=1)
        self.hub.post(ORCH, "50", to=WORKER, kind="request")
        self.assertEqual(self.row()["state"], "working")

    def test_a_worker_that_went_on_by_itself_no_longer_waits(self):
        self.running()
        self.hub.post(WORKER, "Which size?", to=ORCH, kind="question")
        self.clock.tick(minutes=1)
        self.hub.set_status(WORKER, "working", "took 50 from the ticket")
        self.assertEqual(self.row()["state"], "working")

    def test_a_blocked_or_waiting_session_waits(self):
        self.running()
        for state in ("blocked", "waiting"):
            self.hub.set_status(WORKER, state, "no access to the feed")
            self.assertEqual((self.row()["state"], self.row()["text"]), ("waiting", "no access to the feed"))

    def test_a_waiting_worker_that_got_an_answer_no_longer_needs_the_owner(self):
        self.running()
        self.hub.set_status(WORKER, "waiting", "Which size?")
        self.clock.tick(minutes=1)
        self.hub.post(ORCH, "relayed", to=WORKER, kind="event")
        self.assertEqual(self.row()["state"], "waiting")
        self.hub.post(ORCH, "50", to=WORKER, kind="request")
        self.assertEqual(self.row()["state"], "working")
        self.clock.tick(minutes=1)
        self.hub.set_status(WORKER, "waiting", "And the order?")
        self.assertEqual(self.row()["state"], "waiting")

    def test_an_open_permission_waits_with_its_request(self):
        run = self.running()
        perm = permits.ask(self.hub, {**run, "state": "running"}, "rm -r build", "outside the folder")
        row = self.row()
        self.assertEqual((row["state"], row["permits"]),
                         ("waiting", [{"id": perm["id"], "title": "rm -r build", "reason": "outside the folder"}]))

    def test_how_a_worker_ended(self):
        cases = {"done": ("exited", 0, "done"), "failed": ("exited", 1, "blocked"), "stopped": ("stopped", -15, "idle")}
        for want, (state, code, session) in cases.items():
            with self.subTest(state=want):
                run = self.running(f"ABC-{want}")
                self.hub.set_status(run["name"], session, "the end")
                self.end(run, state, code)
                self.assertEqual(self.row(run["name"])["state"], want)

    def test_a_worker_whose_process_vanished_is_lost(self):
        run = self.running()
        self.hub.db.execute("UPDATE runs SET pid = 999999999, supervisor_pid = 999999999 WHERE id = ?", (run["id"],))
        self.assertEqual(self.row()["state"], "lost")

    def test_a_question_of_a_finished_worker_stays_visible(self):
        run = self.running()
        self.hub.post(WORKER, "Which size?", to=ORCH, kind="question")
        self.hub.set_status(WORKER, "blocked", "process exited with code 0 without done")
        self.end(run)
        self.assertEqual((self.row()["state"], self.row()["text"]), ("failed", "Which size?"))

    def test_waiting_workers_come_first_then_live_then_finished_of_the_last_day(self):
        old, done = self.running("OLD-1"), self.running("DONE-1")
        self.end(old)
        self.clock.tick(hours=30)
        self.end(done)
        self.running("LIVE-1")
        self.clock.tick(minutes=1)
        self.running("WAIT-1")
        self.hub.set_status("acme-wait-1-claude", "waiting", "?")
        state = self.host.state()
        self.assertEqual([w["card"] for w in state["workers"]], ["WAIT-1", "LIVE-1", "DONE-1"])
        self.assertEqual(state["hidden"], 1)
        state = self.host.state(all_finished=True)
        self.assertEqual(([w["card"] for w in state["workers"]][-1], state["hidden"]), ("OLD-1", 0))

    def test_a_worker_with_several_runs_is_one_row(self):
        self.end(self.running())
        second = self.running()
        self.assertEqual([(w["name"], w["run"]) for w in self.host.state()["workers"]], [(WORKER, second["id"])])

    def test_the_machine_line(self):
        self.running()
        host = self.host.state()["host"]
        self.assertEqual({k: host[k] for k in ("name", "live", "slots", "memory", "projects", "tools")},
                         {"name": "mac", "live": 1, "slots": 1, "memory": 25, "projects": ["acme"],
                          "tools": ["claude"]})


    def test_a_live_worker_shows_its_last_action(self):
        run = self.running()
        self.assertIsNone(self.row()["action"])
        Path(run["log"]).parent.mkdir(parents=True, exist_ok=True)
        Path(run["log"]).write_text(json.dumps({"type": "assistant", "message": {"id": "m", "content": [
            {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "npm test"}}]}}) + "\n")
        self.assertEqual(self.row()["action"], {"kind": "command", "text": "npm test"})


    def test_secrets_do_not_reach_the_list(self):
        run = self.running()
        self.hub.post(WORKER, "Is password = hunter2 right?", to=ORCH, kind="question")
        permits.ask(self.hub, run, "sqlcmd -S db -P correcthorse")
        self.assertNotRegex(json.dumps(self.host.state()), "hunter2|correcthorse")
        self.hub.set_status(WORKER, "blocked", '{"password": "correcthorse"}')
        self.assertNotIn("correcthorse", json.dumps(self.host.state()))

    def test_a_worker_lost_after_a_long_run_is_shown_from_its_last_sign_of_life(self):
        run = self.running()
        self.clock.tick(hours=30)
        self.hub.set_status(WORKER, "working", "still at it")
        self.hub.db.execute("UPDATE runs SET pid = 999999999, supervisor_pid = 999999999 WHERE id = ?", (run["id"],))
        self.assertEqual(self.row()["state"], "lost")
        self.clock.tick(hours=25)
        self.assertEqual((self.host.state()["workers"], self.host.state()["hidden"]), ([], 1))

    def test_finished_workers_cost_no_scan_of_all_messages_each(self):
        for i in range(12):
            self.end(self.running(f"ABC-{i}"))
        hub = self.host.hub_factory()
        self.addCleanup(hub.close)
        asked: list[str] = []
        hub.db.set_trace_callback(asked.append)
        with patch.object(self.host, "hub_factory", lambda: hub), patch.object(hub, "close"):
            self.host.state()
        self.assertLess(len([q for q in asked if "FROM messages" in q and "recipient =" not in q]), 4)


class ProjectsTest(Base):
    def test_a_machine_without_tools_is_checked_all_the_same(self):
        self.host.config = replace(self.host.config, tools=())
        self.assertEqual(self.host.doctor(), [])

    def test_a_worker_names_its_project_as_the_config_does(self):
        self.running()
        [seen] = self.host.sync()["workers"]
        self.assertEqual((seen["project"], seen["listed"]), (self.repo.name, "acme"))

    def test_a_clone_made_meanwhile_is_found_by_itself(self):
        found: dict[str, list[Path]] = {}
        with patch("asf_console.local.clones.by_origin", side_effect=lambda roots, missing: dict(found)) as scan:
            host = LocalHost(replace(self.host.config, wanted={"shop": "x/shop"}), hub_factory=self.host.hub_factory,
                             probe=lambda: self.snap)
            found["shop"] = [self.repo]
            self.assertNotIn("shop", host.state()["host"]["projects"])  # looked a moment ago
            with patch("asf_console.local.time.monotonic", return_value=time.monotonic() + 61):
                self.assertIn("shop", host.state()["host"]["projects"])
                host.state()
        self.assertEqual(scan.call_count, 2)

    def test_the_machine_line_stands_a_project_found_while_it_is_made(self):
        projects = self.host.config.projects
        real = self.host._orchestration

        def grows(project: str):
            projects[f"new{len(projects)}"] = self.repo
            real(project)

        with patch.object(self.host, "_orchestration", side_effect=grows):
            self.assertIn("acme", self.host.state()["host"]["projects"])


class ActionTest(Base):
    def test_answers_carry_no_command_line(self):
        run = self.running()
        perm = permits.ask(self.hub, run, "rm -r build")
        self.assertEqual(self.host.permit(perm["id"], False), {"id": perm["id"], "state": "denied"})
        self.assertEqual(self.host.tell(WORKER, "Use cursors"), {"how": "message", "name": WORKER})
        self.end(run)
        self.assertEqual(self.host.tell(WORKER, "Go on"), {"how": "resume", "name": WORKER})
        self.assertEqual(self.host.dispatch("acme", "ABC-9", "b", "claude"), {"name": "acme-abc-9-claude"})

    def test_a_message_goes_from_the_owner_who_is_a_human(self):
        self.running()
        self.assertEqual(self.host.tell(WORKER, "Use cursors")["how"], "message")
        self.host.tell(WORKER, "Stop that", now=True)
        self.assertEqual(self.hub.session("owner")["tool"], "human")
        told = [(m["sender"], m["text"], m["mode"]) for m in self.hub.feed() if m["recipient"] == WORKER]
        self.assertEqual(told, [("owner", "Use cursors", "steer"), ("owner", "Stop that", "interrupt")])

    def test_resuming_a_worker_tells_its_orchestrator(self):
        self.end(self.running())
        self.assertEqual(self.host.tell(WORKER, "Add a test")["how"], "resume")
        note = [m for m in self.hub.feed() if m["recipient"] == ORCH][-1]
        self.assertEqual((note["sender"], note["kind"]), ("owner", "event"))
        self.assertIn("Add a test", note["text"])
        with self.assertRaises(HubError):
            self.host.tell("nobody", "hi")

    def test_a_double_click_on_a_finished_worker_starts_one_run(self):
        self.end(self.running())
        self.host.tell(WORKER, "Add a test")
        self.assertEqual(self.host.tell(WORKER, "Add a test")["how"], "message")
        self.assertEqual(self.hub.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 2)

    def test_stop_and_permit_act_as_the_owner(self):
        run = self.running()
        perm = permits.ask(self.hub, run, "rm -r build")
        self.host.permit(perm["id"], True)
        self.assertEqual(permits.get(self.hub, perm["id"])["decided_by"], "owner")
        with patch.object(dispatch, "stop", return_value={"name": WORKER, "state": "stopped", "argv": "x"}) as stop:
            self.assertEqual(self.host.stop(WORKER), {"name": WORKER, "state": "stopped"})
        self.assertEqual(stop.call_args.args[1:], (WORKER, "owner"))


class BrokenOffTest(Base):
    def since(self) -> float:
        return self.clock().timestamp()

    def test_a_long_message_is_recognised_although_the_hub_cut_it(self):
        self.running()
        self.clock.tick(minutes=1)
        text = "x" * 5000
        self.host.tell(WORKER, text)
        self.assertEqual(self.host.done_since("tell", {"worker": WORKER, "text": text}, self.since())["how"], "message")

    def test_only_a_stop_made_since_then_counts(self):
        run = self.running()
        params = {"worker": WORKER}
        self.hub.post("owner", f"stopped {WORKER}", to=WORKER, kind="event")
        self.hub.db.execute("UPDATE runs SET state = 'stopped' WHERE id = ?", (run["id"],))
        self.assertEqual(self.host.done_since("stop", params, self.since())["state"], "stopped")
        self.clock.tick(minutes=1)
        self.assertIsNone(self.host.done_since("stop", params, self.since()))  # the second one is to kill it
        self.end(run, "stopped")
        self.assertEqual(self.host.done_since("stop", params, self.since())["state"], "stopped")
        self.clock.tick(minutes=1)
        self.assertIsNone(self.host.done_since("stop", params, self.since()))

    def test_a_resume_whose_supervisor_never_started_is_undone(self):
        self.end(self.running())
        self.clock.tick(minutes=1)
        self.host.tell(WORKER, "Add a test")
        self.hub.db.execute("UPDATE runs SET supervisor_pid = 999999999 WHERE state = 'starting'")
        with patch("asf_console.local.START_WAIT", 0):
            self.assertIsNone(self.host.done_since("tell", {"worker": WORKER, "text": "Add a test"}, self.since()))
        self.assertEqual(self.hub.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
        self.assertEqual(self.hub.db.execute("SELECT COUNT(*) FROM messages WHERE text = 'Add a test'").fetchone()[0], 0)


class UndoTest(unittest.TestCase):
    """Taking back a launch that died midway, on real git."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pc = Computer(Path(tmp.name).resolve(), "pc", origin(Path(tmp.name).resolve()))
        self.host = LocalHost(HostConfig("pc", {"other": self.pc.home / "other" / "acme-api", "acme-api": self.pc.repo}),
                              hub_factory=self.pc.hub)
        shutil.copytree(self.pc.repo, self.pc.home / "other" / "acme-api")
        self.base = git(self.pc.repo, "rev-parse", "HEAD")
        self.tree = self.pc.src / "acme-api-ABC-1"
        self.hub = self.pc.hub()
        self.addCleanup(self.hub.close)
        self.params = {"project": "acme-api", "name": "w-pc", "reuse": False, "base": self.base}

    def launch(self, name: str = "w-pc", pid: int = 999999999, lock: bool = True) -> None:
        """What is left of a launch: its row, and with `lock` the ticket, the folder and the branch."""
        self.hub.db.execute(
            "INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, branch, argv, state, started_at, "
            "supervisor_pid) VALUES (?, 'claude', 'orch', 'acme-api', 'ABC-1', 'ticket:ABC-1', ?, 'feature/ABC-1', '[]', "
            "'starting', ?, ?)", (name, str(self.tree), self.hub._now(), pid))
        if lock:
            self.hub.claim(name, "ticket:ABC-1")
            git(self.pc.repo, "worktree", "add", "-b", "feature/ABC-1", str(self.tree), self.base)

    def undo(self) -> None:
        with patch("asf_console.local.START_WAIT", 0):
            self.assertIsNone(self.host.done_since("dispatch", self.params, time.time() - 60))

    def branches(self, repo: Path) -> str:
        return git(repo, "branch", "--list", "feature/ABC-1")

    def test_its_own_folder_and_branch_go(self):
        self.launch()
        self.undo()
        self.assertEqual((self.tree.exists(), self.branches(self.pc.repo)), (False, ""))

    def test_the_branch_of_another_clone_with_the_same_folder_name_stays(self):
        other = self.pc.home / "other" / "acme-api"
        git(other, "branch", "feature/ABC-1")
        self.launch()
        self.undo()
        self.assertIn("feature/ABC-1", self.branches(other))

    def test_the_work_of_somebody_who_took_the_ticket_meanwhile_stays(self):
        self.launch(lock=False)
        self.launch("by-hand", pid=os.getpid())
        self.undo()
        self.assertTrue((self.tree / "a.txt").is_file())
        self.assertIn("feature/ABC-1", self.branches(self.pc.repo))

    def test_a_branch_that_has_commits_stays(self):
        self.launch()
        (self.tree / "b.txt").write_text("work")
        git(self.tree, "add", ".")
        git(self.tree, "commit", "-q", "-m", "work")
        self.undo()
        self.assertTrue((self.tree / "b.txt").is_file())
        self.assertIn("feature/ABC-1", self.branches(self.pc.repo))


class DispatchTest(Base):
    def briefs(self) -> list[str]:
        return sorted(str(p.relative_to(self.repo.parent)) for p in self.repo.parent.rglob("brief*.md"))

    def test_a_launch_writes_the_brief_beside_the_orchestrators(self):
        run = dispatch.last_run(self.hub, self.host.dispatch("acme", "ABC-9", "# Paging\n", "claude", model="opus")["name"])
        self.assertEqual((run["name"], run["orchestrator"]), ("acme-abc-9-claude", "owner"))
        [path] = self.briefs()
        self.assertEqual(path, "temp/plans/orchestrate/ABC-9/brief.md")
        self.assertEqual((self.repo.parent / path).read_text(), "# Paging\n")
        self.assertIn("opus", json.loads(run["argv"]))

    def test_an_earlier_brief_is_kept(self):
        self.end(dispatch.last_run(self.hub, self.host.dispatch("acme", "ABC-9", "first", "claude")["name"]))
        self.host.runner = FakeRunner()
        with self.assertRaises(HubError):  # the worktree of the first launch is still there
            self.host.dispatch("acme", "ABC-9", "second", "claude")
        self.assertEqual(self.briefs(), ["temp/plans/orchestrate/ABC-9/brief.md"])
        (self.repo.parent / "acme-ABC-9").rmdir()
        self.host.dispatch("acme", "ABC-9", "second", "claude")
        folder = self.repo.parent / "temp" / "plans" / "orchestrate" / "ABC-9"
        self.assertEqual([(folder / n).read_text() for n in ("brief.md", "brief-2.md")], ["first", "second"])

    def test_wrong_input_is_refused_before_anything_is_written(self):
        cases = [("acme", "../../x", "b", "claude"), ("acme", "..", "b", "claude"), ("nope", "ABC-9", "b", "claude"),
                 ("acme", "ABC-9", "  ", "claude"), ("acme", "ABC-9", "b", "antigravity"), ("acme", "", "b", "claude")]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(HubError):
                self.host.dispatch(*case)
        self.assertEqual((self.briefs(), self.spawner.calls), ([], []))

    def test_a_project_without_orchestration_is_refused_with_the_reason(self):
        self.set_config({})
        with self.assertRaisesRegex(HubError, "orchestration"):
            self.host.dispatch("acme", "ABC-9", "b", "claude")
        self.assertEqual(self.briefs(), [])

    def test_a_refused_launch_leaves_no_brief(self):
        self.snap = Snapshot(total=32 * GB, available=1 * GB, cpus=12, load=1.0, boot=None)
        with patch.dict(os.environ, {"ASF_HUB_RESOURCES": "on"}), self.assertRaises(NoRoom):
            self.host.dispatch("acme", "ABC-9", "b", "claude")
        self.assertFalse((self.repo.parent / "temp" / "plans" / "orchestrate" / "ABC-9").exists())


    def test_a_brief_whose_run_exists_is_kept(self):
        self.spawner.error = OSError("no python")
        with self.assertRaisesRegex(HubError, "no python"):
            self.host.dispatch("acme", "ABC-9", "b", "claude")
        self.assertEqual(self.briefs(), ["temp/plans/orchestrate/ABC-9/brief.md"])


class TranscriptTest(Base):
    def test_the_last_events_first_and_nothing_when_unchanged(self):
        self.running()
        for i in range(5):
            self.hub.post(WORKER, f"step {i}")
        with patch("asf_console.local.PAGE_EVENTS", 3):
            got = self.host.transcript(WORKER)
            self.assertEqual((got["total"], got["start"], [e["text"] for e in got["events"]]),
                             (6, 3, ["step 2", "step 3", "step 4"]))
            self.assertEqual(len(self.host.transcript(WORKER, start=0)["events"]), 6)
            self.assertEqual(self.host.transcript(WORKER, start=3, version=got["version"]), {"unchanged": True})
            self.hub.post(WORKER, "step 5")
            self.assertEqual(self.host.transcript(WORKER, start=3, version=got["version"])["events"][-1]["text"],
                             "step 5")

    def test_a_message_to_everyone_is_the_workers_own_and_others_are_not(self):
        self.running()
        self.hub.post(WORKER, "for all")
        self.hub.post(ORCH, "to someone else", to="acme-x-claude")
        self.assertEqual([e["text"] for e in self.host.transcript(WORKER)["events"]][1:], ["for all"])

    def test_an_unknown_worker_is_an_error(self):
        with self.assertRaises(HubError):
            self.host.transcript("nobody")


if __name__ == "__main__":
    unittest.main()
