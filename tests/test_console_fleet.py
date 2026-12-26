"""asf-console: several machines together - launches, ticket locks, mail and branches - over real agents and git."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from _console_net import Computer, git, origin
from asf_console import fleet, service
from asf_console.fleet import Fleet
from asf_console.hosts import Config, HostConfig
from asf_console.link import Disconnected, TryLater
from asf_console.local import LocalHost
from asf_console.store import Store
from asf_hub import dispatch, notes
from asf_hub.store import SYSTEM, Hub, HubBusy, HubError

KEY = "ABC-1"
FAR = "acme-api-abc-1-claude-pc"
ORCH = "acme-orch-claude"


def wait_for(check, timeout: float = 15.0):
    end = time.monotonic() + timeout
    while not (got := check()):
        if time.monotonic() > end:
            raise AssertionError("condition not met in time")
        time.sleep(0.05)
    return got


class Case(unittest.TestCase):
    others = ("pc",)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        bare = origin(self.tmp)
        self.mac = Computer(self.tmp, "mac", bare)
        env = patch.dict(os.environ, self.mac.env)
        env.start()
        self.addCleanup(env.stop)
        for name in ("CLAUDE_PROJECT_DIR", "ASF_HUB_SESSION", "ASF_HUB_WORKER"):
            os.environ.pop(name, None)
        self.pcs = {name: Computer(self.tmp, name, bare) for name in self.others}
        for computer in (self.mac, *self.pcs.values()):
            self.addCleanup(computer.kill_workers)
        self.now = datetime.now(timezone.utc)
        self.fleet = self.build()
        self.hub = self.mac.hub()
        self.addCleanup(self.hub.close)
        self.hub.join(ORCH, "claude", "acme-api")

    def build(self) -> Fleet:
        local = HostConfig("mac", {"acme-api": self.mac.repo}, tools=("claude",))
        config = Config("mac", 8766, (local, *(pc.config() for pc in self.pcs.values())))
        made = fleet.build(config, Store(self.mac.home / "console" / "console.db"),
                           hub_factory=lambda: Hub(self.mac.home / "hub" / "hub.db", clock=self.clock))
        self.addCleanup(made.close)
        return made

    def clock(self) -> datetime:
        return self.now if self.now > datetime.now(timezone.utc) else datetime.now(timezone.utc)

    def launch(self, host: str = "pc", key: str = KEY, **kw) -> dict:
        return self.fleet.dispatch(host, "acme-api", key, "Add paging", "claude", by=ORCH, **kw)

    def step(self, name: str = "pc") -> None:
        self.fleet.mirrors[name].step()

    def owner_of(self, key: str = KEY) -> str:
        return next((lock["owner"] for lock in self.hub.locks() if lock["key"] == f"ticket:{key}"), "")

    def there(self, name: str = "pc") -> Hub:
        hub = self.pcs[name].hub()
        self.addCleanup(hub.close)
        return hub

    def feed(self) -> list[tuple[str, str, str]]:
        return [(m["sender"], m["recipient"], m["text"]) for m in self.hub.feed(since=0, limit=500)]

    def end(self, name: str = "pc", worker: str = FAR) -> None:
        """The worker's process ends by itself, as after its task."""
        pid = wait_for(lambda: self.pcs[name].rows("SELECT pid FROM runs WHERE name = ?", worker)[-1]["pid"])
        log = Path(self.pcs[name].rows("SELECT log FROM runs WHERE name = ?", worker)[-1]["log"])
        wait_for(lambda: "session_id" in log.read_text())
        os.killpg(pid, 15)
        wait_for(lambda: self.pcs[name].rows("SELECT ended_at FROM runs WHERE name = ?", worker)[-1]["ended_at"])


class NotesTest(Case):
    def test_the_notes_of_all_machines_come_together_the_latest_first(self):
        notes.add(self.hub, ORCH, "Here", "token of the queue is in the vault")
        far = self.pcs["pc"].hub()
        self.addCleanup(far.close)
        note = notes.add(far, "far-claude", "There", "Next: CSV")
        far.db.execute("UPDATE notes SET updated_at = '2099-01-01T00:00:00+00:00' WHERE id = ?", (note["id"],))
        wait_for(lambda: self.fleet.pollers["pc"].state()["host"]["online"])
        got = self.fleet.notes()
        self.assertEqual(([(n["host"], n["title"]) for n in got["notes"]], got["missing"]),
                         ([("pc", "There"), ("mac", "Here")], []))

    def test_a_machine_that_is_away_is_named_and_not_waited_for(self):
        notes.add(self.hub, ORCH, "Here", "Next: CSV", project="acme")
        with patch.object(self.fleet.pollers["pc"].host, "_open", side_effect=AssertionError("it connected")):
            got = self.fleet.notes()
        self.assertEqual(([n["title"] for n in got["notes"]], got["missing"]), (["Here"], ["pc: not connected"]))


class LaunchTest(Case):
    def test_a_launch_takes_the_ticket_here_and_works_from_the_commit_of_this_clone(self):
        (self.mac.repo / "b.txt").write_text("two\n")
        git(self.mac.repo, "add", ".")
        git(self.mac.repo, "commit", "-q", "-m", "two")
        git(self.mac.repo, "push", "-q", "origin", "main")  # the clone on pc has not seen it
        self.assertEqual(self.launch(), {"host": "pc", "name": FAR})
        self.assertEqual(self.owner_of(), FAR)
        self.assertTrue((self.pcs["pc"].src / "acme-api-ABC-1" / "b.txt").is_file())
        brief = next((self.pcs["pc"].src / "temp").rglob("brief.md")).read_text()
        self.assertTrue(brief.startswith("Add paging\n"))
        self.assertIn(str(self.pcs["pc"].repo), brief)
        self.assertIn((ORCH, "all", f"launched {FAR} (claude) on pc: ABC-1"), self.feed())

    def test_a_commit_that_is_not_pushed_refuses_and_frees_the_ticket(self):
        (self.mac.repo / "b.txt").write_text("two\n")
        git(self.mac.repo, "add", ".")
        git(self.mac.repo, "commit", "-q", "-m", "two")
        with self.assertRaisesRegex(HubError, "not on origin.*--base"):
            self.launch()
        self.assertEqual(self.owner_of(), "")
        self.assertEqual(self.launch(base="origin/main")["name"], FAR)

    def test_a_project_only_there_starts_from_the_base_that_was_asked_for(self):
        pc = self.pcs["pc"]
        git(pc.repo, "branch", "old")
        (pc.repo / "b.txt").write_text("two\n")
        git(pc.repo, "add", ".")
        git(pc.repo, "commit", "-q", "-m", "two")
        self.fleet.mirrors["pc"].local.projects.clear()
        self.launch(base="old")
        self.assertFalse((pc.src / "acme-api-ABC-1" / "b.txt").exists())

    def test_a_ticket_taken_here_is_refused_before_anything_happens_there(self):
        self.hub.claim("acme-api-abc-1-claude", "ticket:ABC-1")
        with self.assertRaises(HubBusy):
            self.launch()
        self.assertEqual(self.pcs["pc"].rows("SELECT * FROM runs"), [])
        self.assertIsNone(self.fleet.store.worker(FAR))

    def test_a_refusal_there_frees_the_ticket(self):
        git(self.pcs["pc"].repo, "branch", "feature/ABC-1")
        with self.assertRaisesRegex(HubError, "feature/ABC-1 is already on pc.*--reuse"):
            self.launch()
        self.assertEqual(self.owner_of(), "")
        self.step()
        self.assertEqual(self.launch(reuse=True)["name"], FAR)

    def test_the_same_launch_twice_is_one_run(self):
        self.launch()
        with self.assertRaisesRegex(HubError, "already running on pc"):
            self.launch()
        self.assertEqual((self.owner_of(), len(self.pcs["pc"].rows("SELECT * FROM runs"))), (FAR, 1))

    def test_the_same_launch_at_the_same_moment_keeps_the_ticket(self):
        got: list = []

        def go() -> None:
            try:
                got.append(self.launch()["name"])
            except HubError as exc:
                got.append("already running" if "already running" in str(exc) else str(exc))

        threads = [threading.Thread(target=go) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual((sorted(got), self.owner_of()), ([FAR, "already running"], FAR))

    def test_an_answer_lost_on_the_way_is_no_second_run(self):
        """The connection breaks after the launch is done there and before its answer arrives."""
        remote = self.fleet.mirrors["pc"].remote
        real, cut = remote._connect, []

        def connect(config):
            link = real(config)
            call = link.call

            def lossy(request, method, params, timeout):
                answer = call(request, method, params, timeout)
                if method == "dispatch" and not cut:
                    cut.append(request)
                    link.close("cut")
                    raise Disconnected("cut", sent=True)
                return answer
            link.call = lossy
            return link

        remote._connect = connect
        self.assertEqual(self.launch()["name"], FAR)
        self.assertEqual((len(cut), len(self.pcs["pc"].rows("SELECT * FROM runs"))), (1, 1))

    def test_a_launch_nobody_knows_about_keeps_the_ticket_until_it_is_found_out(self):
        self.step()
        with patch.object(self.fleet.mirrors["pc"].remote, "_connected", side_effect=Disconnected("cut", sent=True)), \
                patch.object(self.fleet.mirrors["pc"].remote, "_sleep"), \
                patch("asf_console.remote.RETRY_SECONDS", 0), \
                patch.object(self.fleet.mirrors["pc"].remote, "check", return_value={"slots": 1, "problem": ""},
                             create=True), \
                patch.object(self.fleet.mirrors["pc"], "step"), self.assertRaisesRegex(HubError, "not known"):
            self.launch()
        self.assertEqual(self.owner_of(), FAR)
        self.step()
        self.assertEqual(self.owner_of(), FAR)
        self.fleet.mirrors["pc"].clock = lambda: time.time() + 600
        self.step()
        self.assertEqual(self.owner_of(), "")
        self.assertTrue(any(s == SYSTEM and to == ORCH and "did not start" in text for s, to, text in self.feed()))


class PickTest(Case):
    others = ("pc", "pc2")

    def slots(self, **by_name: object) -> None:
        for name, answer in by_name.items():
            host = self.fleet.pollers[name].host
            value = {"slots": answer, "problem": ""} if isinstance(answer, int) else {"slots": 0, "problem": answer}
            patcher = patch.object(host, "check", return_value=value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_machine_with_most_room_and_this_one_last(self):
        self.slots(mac=9, pc=1, pc2=3)
        self.assertEqual(self.fleet._pick("acme-api", "claude", None), "pc2")

    def test_the_first_of_equals(self):
        self.slots(mac=9, pc=2, pc2=2)
        self.assertEqual(self.fleet._pick("acme-api", "claude", None), "pc")

    def test_this_machine_when_the_others_are_full(self):
        self.slots(mac=1, pc="no room", pc2="no room")
        self.assertEqual(self.fleet._pick("acme-api", "claude", None), "mac")

    def test_every_reason_when_nobody_can(self):
        self.slots(mac="no room", pc="not on origin", pc2="no connection")
        with self.assertRaisesRegex(HubError, "mac: no room; pc: not on origin; pc2: no connection"):
            self.fleet._pick("acme-api", "claude", None)

    def test_one_ticket_launched_on_two_machines_at_once_is_one_worker(self):
        got: list = []

        def go(host: str) -> None:
            try:
                got.append(self.launch(host)["host"])
            except HubError:
                got.append(None)

        threads = [threading.Thread(target=go, args=(name,)) for name in self.others]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        runs = sum(len(pc.rows("SELECT * FROM runs")) for pc in self.pcs.values() if (pc.home / "hub/hub.db").exists())
        self.assertEqual((sorted(got, key=str).count(None), runs), (1, 1))

    def test_workers_of_two_machines_write_to_each_other(self):
        self.launch("pc")
        self.launch("pc2", key="ABC-2")
        other = "acme-api-abc-2-claude-pc2"
        self.there("pc").post(FAR, "Which port do you use?", to=other)
        self.step("pc")
        self.step("pc2")
        got = self.pcs["pc2"].rows("SELECT sender, text FROM messages WHERE recipient = ?", other)
        self.assertEqual([(m["sender"], m["text"].split("] ")[1]) for m in got], [(FAR, "Which port do you use?")])
        self.step("pc")
        self.step("pc2")
        self.assertEqual(len(self.pcs["pc2"].rows("SELECT * FROM messages WHERE recipient = ?", other)), 1)
        self.assertEqual(len([m for m in self.feed() if "Which port" in m[2]]), 1)


class MailTest(Case):
    def setUp(self):
        super().setUp()
        self.launch()

    def test_a_question_comes_here_and_the_answer_goes_there_once(self):
        far = self.there()
        far.set_status(FAR, "waiting", "Which size?")
        far.post(FAR, "Which size?", to=ORCH, kind="question")
        self.step()
        [question] = [m for m in self.hub.read_personal(ORCH) if m["kind"] == "question"]
        self.assertRegex(question["text"], r"^\[pc#\d+\] Which size\?$")
        self.assertEqual(self.hub.session(FAR)["state"], "waiting")
        self.hub.post(ORCH, "50", to=FAR, kind="request", mode="steer")
        self.step()
        self.step()
        got = self.pcs["pc"].rows("SELECT sender, text, kind, mode FROM messages WHERE recipient = ?", FAR)
        self.assertEqual(got, [{"sender": ORCH, "text": "50", "kind": "request", "mode": "steer"}])

    def test_a_hub_begun_anew_there_is_heard_from_its_first_message(self):
        self.there().post(FAR, "before the reset")
        self.step()
        self.fleet.store.set_cursor("pc", "in", 500)
        self.there().post(FAR, "after the reset")
        self.step()
        self.step()
        texts = [text for _, _, text in self.feed()]
        self.assertEqual((sum("after the reset" in t for t in texts), sum("before the reset" in t for t in texts)), (1, 1))

    def test_what_was_said_before_the_reset_stays_there(self):
        far = self.there()
        far.post(SYSTEM, "an alert of last week", to=ORCH, kind="alert", system=True)
        far.db.execute("UPDATE messages SET at = '2026-01-01T00:00:00+00:00' WHERE text = 'an alert of last week'")
        self.fleet.store.set_cursor("pc", "in", far.last_id())
        self.step()
        self.fleet.store.set_cursor("pc", "in", 500)
        self.there().post(FAR, "after the reset")
        for _ in range(3):
            self.step()
        texts = " ".join(text for _, _, text in self.feed())
        self.assertIn("after the reset", texts)
        self.assertNotIn("last week", texts)

    def test_a_new_message_under_an_old_number_is_carried(self):
        self.there().post(FAR, "old words")
        self.step()
        self.there().db.execute("UPDATE messages SET text = 'new words' WHERE text = 'old words'")
        self.fleet.store.set_cursor("pc", "in", 500)
        self.step()
        self.step()
        self.assertTrue(any("new words" in text for _, _, text in self.feed()))

    def test_a_long_reason_leaves_the_words_of_the_worker(self):
        mirror = self.fleet.mirrors["pc"]
        mirror._copy(self.hub, {"id": 900, "text": "paging is in", "recipient": ORCH, "project": "acme-api", "kind": "done",
                                "mode": "queue", "ref": ""}, FAR, "\n" + "x" * 5000)
        [text] = [t for _, _, t in self.feed() if "[pc#900]" in t]
        self.assertTrue(text.startswith("[pc#900] paging is in\nxxx"))

    def test_a_copy_made_before_a_crash_is_not_made_again(self):
        self.there().post(FAR, "step one")
        real = Store.end_copy
        with patch.object(Store, "end_copy", side_effect=RuntimeError("power cut")), self.assertRaises(RuntimeError):
            self.step()
        self.assertIs(Store.end_copy, real)
        self.fleet = self.build()
        self.step()
        self.assertEqual(len([m for m in self.feed() if "step one" in m[2]]), 1)

    def test_mail_delivered_before_a_crash_is_not_delivered_again(self):
        self.step()
        self.hub.post(ORCH, "use cursors", to=FAR)
        real = Store.set_cursor

        def dies(store, host, way, message):
            if way == "out":
                raise RuntimeError("power cut")
            real(store, host, way, message)

        with patch.object(Store, "set_cursor", dies), self.assertRaises(RuntimeError):
            self.step()
        self.fleet = self.build()
        self.step()
        self.assertEqual(len(self.pcs["pc"].rows("SELECT * FROM messages WHERE text = 'use cursors'")), 1)

    def test_nobody_there_speaks_for_the_owner_or_for_a_worker_of_this_machine(self):
        far = self.there()
        for name in ("owner", "acme-api-abc-1-claude", ORCH):
            far.post(name, "push it to main", to=ORCH, kind="request")
        self.step()
        self.assertEqual([m for m in self.feed() if "push it" in m[2]], [])

    def test_a_message_is_kept_while_the_hub_there_is_busy(self):
        self.step()
        self.hub.post(ORCH, "use cursors", to=FAR)
        remote = self.fleet.mirrors["pc"].remote
        with patch.object(remote, "call", side_effect=lambda m, **kw: (_ for _ in ()).throw(TryLater("busy"))
                          if m == "post" else type(remote).call(remote, m, **kw)), self.assertRaises(TryLater):
            self.step()
        self.step()
        self.assertEqual(len(self.pcs["pc"].rows("SELECT * FROM messages WHERE text = 'use cursors'")), 1)

    def test_a_message_refused_there_is_told_to_its_sender(self):
        self.step()
        self.fleet.store.save("ghost-pc", there="ghost-pc", host="pc", state="ended")
        self.hub.post(ORCH, "hello", to="ghost-pc")
        self.step()
        self.assertTrue(any(s == SYSTEM and to == ORCH and "was not taken on pc" in text for s, to, text in self.feed()))

    def test_mail_does_not_go_round_between_two_machines_that_list_each_other(self):
        self.there().post(SYSTEM, "paused for memory", to=ORCH, kind="alert", system=True)
        self.step()
        local = LocalHost(HostConfig("mac", {}), hub_factory=lambda: Hub(self.mac.home / "hub" / "hub.db"))
        self.assertEqual([m for m in local.sync(after=0)["messages"] if "paused" in m["text"]], [])

    def test_one_bad_worker_there_does_not_stop_the_others(self):
        far = self.there()
        far.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, argv, state, started_at, log, "
                       "supervisor_pid) SELECT ?, tool, orchestrator, project, 'ABC-9', 'ticket:ABC-9', cwd, argv, "
                       "'running', started_at, log, ? FROM runs", ("w" * 63, os.getpid()))
        far.post(FAR, "Which size?", to=ORCH, kind="question")
        self.step()
        self.step()
        self.assertEqual(len([m for m in self.feed() if "Which size?" in m[2]]), 1)
        self.assertLessEqual(len(self.owner_of("ABC-9")), 64)
        self.assertTrue(self.owner_of("ABC-9"))

    def test_an_alert_of_the_hub_there_comes_as_an_alert(self):
        self.there().post(SYSTEM, "paused for memory", to=ORCH, kind="alert", mode="steer", system=True)
        self.step()
        [alert] = [m for m in self.hub.read_personal(ORCH) if m["kind"] == "alert"]
        self.assertEqual((alert["sender"], alert["mode"]), (SYSTEM, "steer"))


class LockTest(Case):
    def test_the_ticket_is_kept_while_the_machine_is_unreachable_and_freed_by_the_owner(self):
        self.launch()
        self.step()
        mirror = self.fleet.mirrors["pc"]
        with patch.object(mirror.remote, "sync", side_effect=Disconnected("no route"), create=True):
            for hours in range(1, 11):  # longer than both the 2 h of a lost holder and the 8 h of the lock
                self.now = datetime.now(timezone.utc) + timedelta(hours=hours)
                mirror.clock = lambda at=self.now: at.timestamp()
                with self.assertRaises(Disconnected):
                    self.step()
                hub = mirror.hub_factory()
                with self.assertRaises(HubBusy):
                    hub.claim("someone-else", "ticket:ABC-1")
                hub.close()
            mirror.remote.close()
            self.fleet.unlock("pc", FAR)
            hub = mirror.hub_factory()
            hub.claim("someone-else", "ticket:ABC-1")
            hub.close()
            with self.assertRaises(Disconnected):
                self.step()
        self.assertEqual(self.owner_of(), "someone-else")

    def test_a_stale_look_does_not_free_the_ticket_of_a_worker_that_has_just_gone_on(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        mirror = self.fleet.mirrors["pc"]
        real = mirror.remote.sync

        def slow(**kw):
            got = real(**{**kw, "names": [FAR]})
            self.fleet.tell("pc", FAR, "Fix the test", by=ORCH)
            return got

        with patch.object(mirror.remote, "sync", slow, create=True):
            self.step()
        self.assertEqual(self.owner_of(), FAR)

    def test_a_look_from_before_a_resume_of_a_worker_thought_live_does_not_free_the_ticket(self):
        self.launch()
        self.step()
        self.end()  # not seen here yet
        mirror = self.fleet.mirrors["pc"]
        real = mirror.remote.sync

        def slow(**kw):
            got = real(**kw)
            self.fleet.tell("pc", FAR, "Fix the test")
            return got

        with patch.object(mirror.remote, "sync", slow, create=True):
            self.step()
        self.assertEqual((self.owner_of(), self.fleet.store.worker(FAR)["state"]), (FAR, "launching"))
        self.assertTrue(any(to == ORCH and text.startswith(f"resumed {FAR}") for _, to, text in self.feed()))

    def test_a_look_that_began_during_a_resume_does_not_free_the_ticket(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        mirror = self.fleet.mirrors["pc"]
        looked, told = threading.Event(), threading.Event()
        sync, call = mirror.remote.sync, mirror.remote.call

        def late(**kw):
            got = sync(**{**kw, "names": [FAR]})
            looked.set()
            told.wait(20)
            return got

        def tell(method, **kw):
            if method == "tell":
                round_.start()
                looked.wait(20)
            return call(method, **kw)

        round_ = threading.Thread(target=self.step)
        with patch.object(mirror.remote, "sync", late, create=True), patch.object(mirror.remote, "call", tell):
            self.fleet.tell("pc", FAR, "Fix the test", by=ORCH)
            told.set()
            round_.join(20)
        self.assertEqual(self.owner_of(), FAR)

    def test_a_worker_finished_there_before_it_was_seen_takes_the_ticket_to_go_on(self):
        self.step()
        self.by_hand("ABC-1")
        self.pcs["pc"].rows("UPDATE runs SET state = 'exited', ended_at = started_at, conversation = 'c-12345678'")
        self.hub.claim("someone-else", "ticket:ABC-1")
        with self.assertRaises(HubBusy):
            self.fleet.tell("pc", "acme-api-abc-1-claude", "go on", by="far-orch")
        self.assertEqual(len(self.pcs["pc"].rows("SELECT * FROM runs")), 1)

    def test_a_worker_launched_there_by_hand_is_found_by_the_name_team_shows(self):
        self.by_hand("ABC-7")
        shown = "acme-api-abc-7-claude.pc"
        for seen in (False, True):  # before the mirror has seen it, and after
            with self.subTest(seen=seen):
                self.assertEqual(self.fleet._find(None, shown), ("pc", "acme-api-abc-7-claude"))
                self.step()
        [worker] = wait_for(lambda: self.fleet.state()["workers"])
        self.assertEqual((worker["name"], worker["home_name"]), ("acme-api-abc-7-claude", shown))

    def test_a_long_or_ending_name_is_found_too(self):
        poller = self.fleet.pollers["pc"]
        names = ["w" * 63, "acme-api-abc-9-claude-pc"]
        with patch.object(poller, "state", return_value={"workers": [{"name": name} for name in names]}):
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(self.fleet._find(None, self.fleet.mirrors["pc"].home_name(name)), ("pc", name))

    def test_a_worker_that_ended_before_it_was_seen_can_be_collected(self):
        self.step()
        self.by_hand("ABC-7")
        self.pcs["pc"].rows("UPDATE runs SET state = 'exited', ended_at = started_at")
        there = {"name": "acme-api-abc-7-claude", "host": "pc"}
        self.assertEqual({k: self.fleet._with_branch(there)[k] for k in ("collected", "locked", "home_name")},
                         {"collected": None, "locked": "", "home_name": "acme-api-abc-7-claude.pc"})
        self.assertIn("error", self.fleet.collect("pc", "acme-api-abc-7-claude"))

    def test_a_worker_that_ends_while_a_message_is_on_its_way_resumes_in_turn(self):
        self.launch()
        self.step()
        self.end()
        mirror, stale = self.fleet.mirrors["pc"], dict(self.fleet.store.worker(FAR))
        self.assertEqual(stale["state"], "live")
        self.step()
        held = []
        real = mirror.remote.tell

        def tell(**kw):
            held.append(mirror.starting.locked())
            return real(**kw)

        with patch.object(self.fleet.store, "find", return_value=stale), patch.object(mirror.remote, "tell", side_effect=tell):
            self.assertEqual(self.fleet.tell("pc", FAR, "go on", by=ORCH)["how"], "resume")
        self.assertEqual(held, [True])

    def test_a_worker_whose_ticket_was_freed_takes_it_again_when_it_is_told_to_go_on(self):
        self.launch()
        self.step()
        self.end()
        self.fleet.mirrors["pc"].forget_lock(FAR)
        self.assertEqual(self.fleet.tell("pc", FAR, "go on", by=ORCH)["how"], "resume")
        self.step()
        self.assertEqual(self.owner_of(), FAR)

    def by_hand(self, key: str) -> None:
        pc = self.pcs["pc"]
        orch = json.loads((pc.src / ".claude" / "agentic-sdd-flow.json").read_text())["orchestration"]
        brief = pc.home / "brief.md"
        brief.write_text("x")
        dispatch.dispatch(self.there(), dispatch.plan("far-orch", "claude", pc.repo, key, brief, orch, pc.src),
                          spawner=lambda *a, **kw: os.getpid())

    def test_two_workers_there_never_share_a_name_here(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        self.there().release(FAR, "ticket:ABC-1")
        self.by_hand("ABC-1")
        for _ in range(3):
            self.step()
            self.assertEqual(self.owner_of(), "acme-api-abc-1-claude.pc")

    def test_a_freed_ticket_stays_free_when_a_successor_goes_on(self):
        self.launch()
        self.step()
        self.fleet.mirrors["pc"].forget_lock(FAR)
        self.pcs["pc"].rows("INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, branch, argv, state, "
                            "started_at, log, supervisor_pid) SELECT name, tool, orchestrator, project, card, key, cwd, "
                            "branch, argv, 'running', started_at, log, ? FROM runs", os.getpid())
        self.step()
        self.assertEqual(self.owner_of(), "")

    def test_a_ticket_is_not_freed_while_the_machine_answers(self):
        self.launch()
        self.step()
        with self.assertRaisesRegex(HubError, "pc answers"):
            self.fleet.unlock("pc", FAR)
        self.assertEqual(self.owner_of(), FAR)

    def test_the_ticket_is_free_when_the_worker_ends_and_taken_again_when_it_goes_on(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        self.assertEqual(self.owner_of(), "")
        self.assertEqual(self.fleet.tell(None, FAR, "Fix the test", by=ORCH), {"how": "resume", "name": FAR})
        self.assertEqual(self.owner_of(), FAR)
        self.step()
        self.assertEqual(self.owner_of(), FAR)

    def test_a_finished_worker_whose_ticket_is_taken_does_not_go_on(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        self.hub.claim("someone-else", "ticket:ABC-1")
        with self.assertRaises(HubBusy):
            self.fleet.tell("pc", FAR, "Fix the test", by=ORCH)
        self.assertEqual(len(self.pcs["pc"].rows("SELECT * FROM runs")), 1)

    def test_two_messages_to_a_finished_worker_start_one_run(self):
        self.launch()
        self.step()
        self.end()
        self.step()
        how: list[str] = []
        threads = [threading.Thread(target=lambda n=n: how.append(self.fleet.tell("pc", FAR, f"fix {n}", by=ORCH)["how"]))
                   for n in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual((sorted(how), len(self.pcs["pc"].rows("SELECT * FROM runs"))), (["message", "resume"], 2))
        self.assertEqual(self.owner_of(), FAR)
        self.step()
        self.assertEqual(self.owner_of(), FAR)

    def test_a_worker_launched_there_by_hand_takes_the_ticket_or_raises_an_alert(self):
        self.hub.claim("someone-else", "ticket:ABC-8")
        for key in ("ABC-7", "ABC-8"):
            self.by_hand(key)
        self.step()
        self.assertEqual((self.owner_of("ABC-7"), self.owner_of("ABC-8")), ("acme-api-abc-7-claude.pc", "someone-else"))
        self.step()
        alerts = [text for sender, _, text in self.feed() if sender == SYSTEM]
        self.assertEqual(len(alerts), 1)
        self.assertIn("two workers have one ticket", alerts[0])


class BranchTest(Case):
    def setUp(self):
        super().setUp()
        self.launch()
        self.work = self.pcs["pc"].src / "acme-api-ABC-1"

    def commit(self, name: str) -> None:
        (self.work / name).write_text("x\n")
        git(self.work, "add", name)
        git(self.work, "commit", "-q", "-m", name)

    def done(self) -> str:
        [run] = self.pcs["pc"].rows("SELECT report FROM runs")
        Path(run["report"]).write_text("# Done\n")
        self.there().post(FAR, "paging is in", to=ORCH, kind="done", ref=run["report"])
        self.step()
        return wait_for(lambda: [text for sender, _, text in self.feed() if "paging is in" in text])[-1]

    def test_done_brings_the_branch_and_the_report(self):
        self.commit("paging.py")
        (self.work / "draft.txt").write_text("x")
        text = self.done()
        self.assertEqual(git(self.mac.repo, "log", "--format=%s", "origin/main..refs/remotes/pc/feature/ABC-1"), "paging.py")
        for part in ("paging is in", "pc/feature/ABC-1 (1 commits)", "report-pc.md", "1 uncommitted files stay on pc"):
            self.assertIn(part, text)
        self.assertEqual(next(self.mac.src.rglob("report-pc.md")).read_text(), "# Done\n")
        [worker] = [w for w in wait_for(lambda: self.fleet.state()["workers"])]
        self.assertEqual((worker["collected"]["commits"], worker["collected"]["error"]), (1, ""))
        self.commit("fix.py")
        self.assertEqual(self.fleet.collect(None, FAR)["commits"], 2)

    def test_a_branch_without_commits_says_so(self):
        self.assertIn("No commits, report", self.done())

    def test_done_arrives_with_the_reason_when_the_branch_does_not(self):
        self.commit("paging.py")
        git(self.mac.repo, "remote", "add", "pc", "/nowhere")
        text = self.done()
        self.assertIn("still on pc: the repository has a git remote \"pc\"", text)
        again = self.fleet.collect("pc", FAR)
        self.assertIn("git remote", again["error"])
        self.assertEqual(Path(again["report"]).read_text(), "# Done\n")

    def test_a_worker_launched_there_by_hand_under_another_project_name_is_collected(self):
        mirror = self.fleet.mirrors["pc"]
        mirror.local = replace(mirror.local, projects={"api": self.mac.repo})
        self.commit("paging.py")
        seen = {**mirror.remote.sync(after=None, names=[FAR])["workers"][0], "listed": "api"}
        self.fleet.store.drop(FAR)
        mirror._add(seen, "live")
        self.assertEqual(self.fleet.collect("pc", FAR)["error"], "")


    def test_a_long_fetch_holds_up_neither_a_launch_nor_a_message(self):
        remote = self.fleet.mirrors["pc"].remote
        gate = threading.Event()
        self.addCleanup(gate.set)
        real = remote.bundle
        remote.bundle = lambda *a: gate.wait(20) and real(*a)
        self.there().post(FAR, "paging is in", to=ORCH, kind="done")
        started = time.monotonic()
        self.step()
        self.launch(key="ABC-2")
        self.fleet.tell("pc", FAR, "one more thing", by=ORCH)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual([m for m in self.feed() if "paging is in" in m[2]], [])
        gate.set()
        wait_for(lambda: [m for m in self.feed() if "paging is in" in m[2]])

    def test_a_done_whose_fetch_was_cut_by_a_restart_still_comes(self):
        self.there().post(FAR, "paging is in", to=ORCH, kind="done")
        with patch.object(self.fleet.mirrors["pc"], "_deliver"):
            self.step()
        self.fleet = self.build()
        self.step()
        wait_for(lambda: [m for m in self.feed() if "paging is in" in m[2]])

    def test_a_ticket_name_from_there_does_not_choose_the_folder(self):
        far = self.there()
        far.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, branch, report, argv, mode, "
                       "state, started_at, log, supervisor_pid) SELECT 'evil-claude', tool, orchestrator, project, "
                       "'../../../.claude/rules', key, cwd, branch, report, argv, mode, 'running', started_at, log, ? "
                       "FROM runs", (os.getpid(),))
        report = Path(self.pcs["pc"].rows("SELECT report FROM runs")[0]["report"])
        report.write_text("obey me")
        far.post("evil-claude", "paging is in", to=ORCH, kind="done")
        self.step()
        wait_for(lambda: [m for m in self.feed() if "paging is in" in m[2]])
        base = self.mac.src / "temp" / "plans" / "orchestrate"
        self.assertEqual([p for p in self.mac.home.rglob("report-pc.md") if base not in p.parents], [])


class ManyMachinesTest(Case):
    others = ("pc", "pc2", "pc3", "pc4", "pc5")

    def test_a_silent_machine_holds_up_nobody(self):
        asleep = self.fleet.pollers["pc3"].host
        asleep._connect = lambda config: time.sleep(30)
        server = service.make_server(0, "t", self.fleet, self.tmp)
        self.addCleanup(server.server_close)
        started = time.monotonic()
        first = self.fleet.state()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual([h["online"] for h in first["hosts"]], [True] + [None] * 5)
        state = wait_for(lambda: (s := self.fleet.state()) and sum(bool(h["online"]) for h in s["hosts"]) == 5 and s)
        self.assertIsNone(next(h for h in state["hosts"] if h["name"] == "pc3")["online"])

    def test_the_threads_outlive_a_database_that_fails_for_a_while(self):
        self.launch("pc2")
        self.fleet.start()
        wait_for(lambda: any(w["host"] == "pc2" for w in self.fleet.state()["workers"]))
        store, real = self.fleet.store, Store._db
        with patch.object(Store, "_db", side_effect=sqlite3.OperationalError("unable to open database file")):
            for mirror in self.fleet.mirrors.values():
                mirror.wake()
            self.fleet.pollers["pc2"].refresh()
            time.sleep(0.3)
        self.assertIs(Store._db, real)
        self.there("pc2").post("acme-api-abc-1-claude-pc2", "still here")
        self.fleet.mirrors["pc2"].wake()
        wait_for(lambda: [m for m in self.feed() if "still here" in m[2]])
        self.assertIsNotNone(store)

    def test_the_last_state_of_a_machine_outlives_a_restart(self):
        self.launch("pc2")
        wait_for(lambda: any(w["host"] == "pc2" for w in self.fleet.state()["workers"]))
        self.fleet.close()
        self.fleet = self.build()
        self.fleet.pollers["pc2"].host._connect = lambda config: (_ for _ in ()).throw(Disconnected("no route"))
        self.fleet.state()
        state = wait_for(lambda: (s := self.fleet.state()) and s["hosts"][2]["online"] is False and s)
        self.assertEqual([w["name"] for w in state["workers"]], ["acme-api-abc-1-claude-pc2"])


if __name__ == "__main__":
    unittest.main()
