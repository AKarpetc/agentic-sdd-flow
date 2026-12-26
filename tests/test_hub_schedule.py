"""Scheduled runs of the hub: times, the minute tick, the wake alarm of a Mac, and the commands."""
from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import re
import shlex
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import brief, cli, dispatch, notes, power, resources, schedule, schedule_cli
from asf_hub.store import OWNER, Hub, HubError

ME = "shop-dev-claude"
EVENING = datetime(2026, 12, 26, 15, 0, tzinfo=timezone.utc)  # Saturday 20:00 in the test's zone
MIDNIGHT = datetime(2026, 12, 26, 19, 0, tzinfo=timezone.utc)


class Launcher:
    """Stands for dispatch.dispatch: records the plan and writes the run row a real launch leaves."""

    def __init__(self) -> None:
        self.plans: list[dispatch.Plan] = []
        self.briefs: list[str] = []
        self.error: Exception | None = None

    def __call__(self, h: Hub, p: dispatch.Plan) -> dict:
        if self.error:
            raise self.error
        self.plans.append(p)
        self.briefs.append(p.brief.read_text(encoding="utf-8"))
        run_id = h.db.execute(
            "INSERT INTO runs (name, tool, orchestrator, project, card, cwd, report, argv, state, supervisor_pid, started_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 'running', ?, ?)",
            (p.name, p.tool, p.orchestrator, p.project, p.key, str(p.cwd), str(p.report), os.getpid(),
             h.clock().isoformat())).lastrowid
        return dispatch.run_row(h, int(run_id or 0))


class ScheduleCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.tmp / "hub"), "TZ": "Etc/GMT-5"})
        env.start()
        self.addCleanup(time.tzset)
        self.addCleanup(env.stop)
        time.tzset()
        for key in ("ASF_HUB_SESSION", "ASF_HUB_WORKER"):
            os.environ.pop(key, None)
        self.boot = datetime(2026, 12, 20, tzinfo=timezone.utc)
        probe = patch.object(resources, "probe", lambda: resources.Snapshot(None, None, None, None, self.boot))
        probe.start()
        self.addCleanup(probe.stop)
        self.root = self.tmp / "shop"
        (self.root / ".claude").mkdir(parents=True)
        (self.root / ".git").mkdir()
        self.config({"orchestration": {}})
        self.now = EVENING
        self.hub = Hub(clock=lambda: self.now)
        self.addCleanup(self.hub.close)
        self.launch = Launcher()

    def config(self, data: dict) -> None:
        (self.root / ".claude" / "agentic-sdd-flow.json").write_text(json.dumps(data), encoding="utf-8")

    def git_repository(self) -> None:
        for args in (["init", "-q"], ["-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-qm", "x", "--allow-empty"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, timeout=20)

    def run_row(self, name: str, state: str, at: datetime, pid: int | None = None, supervisor: int | None = None) -> None:
        """A row an earlier or a concurrent launch left."""
        self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, cwd, argv, state, pid, supervisor_pid, started_at) "
                            "VALUES (?, 'claude', 'owner', '/', '[]', ?, ?, ?, ?)", (name, state, pid, supervisor, at.isoformat()))

    def add(self, **kw) -> dict:
        return schedule.add(self.hub, ME, **{"at": "00:00", "key": "ABC-7", "task": "Run the load tests", "root": self.root,
                                             "repo": self.root, **kw})

    def tick(self, now: datetime | None = None) -> list[str]:
        self.now = now or self.now
        return schedule.tick(self.hub, self.launch)

    def finish(self, run_id: int) -> None:
        self.hub.db.execute("UPDATE runs SET state = 'exited', exit_code = 0, supervisor_pid = NULL WHERE id = ?", (run_id,))


class TimeTest(ScheduleCase):
    def test_a_time_alone_is_its_next_local_occurrence(self):
        self.assertEqual(self.add(at="00:00")["next_at"], MIDNIGHT.isoformat())
        self.assertEqual(self.add(at="21:30", key="ABC-8")["next_at"], "2026-12-26T16:30:00+00:00")

    def test_a_date_and_time_is_that_moment(self):
        self.assertEqual(self.add(at="2026-12-28 09:00")["next_at"], "2026-12-28T04:00:00+00:00")

    def test_a_repeated_run_starts_on_the_first_of_its_days(self):
        self.assertEqual(self.add(every="weekdays")["next_at"], "2026-12-27T19:00:00+00:00")
        self.assertEqual(self.add(every="wed,sun", key="ABC-8")["next_at"], MIDNIGHT.isoformat())
        self.assertEqual(self.add(every="day", key="ABC-9")["next_at"], MIDNIGHT.isoformat())

    def test_a_time_that_makes_no_sense_is_refused(self):
        for problem, kw in {"has passed": {"at": "2026-12-25 09:00"}, "HH:MM": {"at": "midnight"}, "24:10": {"at": "24:10"},
                            "mon,thu": {"every": "someday"}, "days like": {"every": "monthly"}, "with --every": {"at": "2026-12-28 09:00", "every": "day"}}.items():
            with self.subTest(problem), self.assertRaisesRegex(HubError, problem):
                self.add(**kw)


class AddTest(ScheduleCase):
    def test_what_could_not_start_at_night_is_refused_at_once(self):
        for problem, kw in {"task is empty": {"task": " "}, "password or a token": {"task": "login with password=Hunter2secret"},
                            "up to 30": {"key": "x" * 31}, "not a git repository": {"repo": self.tmp},
                            "one of claude": {"tool": "vim"}}.items():
            with self.subTest(problem), self.assertRaisesRegex(HubError, problem):
                self.add(**kw)
        self.git_repository()
        with self.assertRaisesRegex(HubError, "no-such-ref"):
            self.add(worktree=True, base="no-such-ref")
        self.config({})
        with self.assertRaisesRegex(HubError, "no 'orchestration' block"):
            self.add()
        self.assertEqual(schedule.listing(self.hub), [])

    def test_a_worker_neither_plans_nor_starts_nor_cancels_runs(self):
        row = self.add()
        with patch.dict(os.environ, {"ASF_HUB_WORKER": "1"}):
            for act in (lambda: self.add(at="03:00"), lambda: schedule.run_now(self.hub, row["id"], self.launch),
                        lambda: schedule.cancel(self.hub, ME, row["id"])):
                with self.assertRaisesRegex(HubError, "worker"):
                    act()

    def test_the_check_asks_for_the_programs_the_waiting_runs_start(self):
        self.assertEqual(schedule.tools(self.hub), {"claude"})
        self.config({"orchestration": {"tools": {"antigravity": {"command": "/opt/agy"}}}})
        self.add(tool="antigravity")
        self.assertEqual(schedule.tools(self.hub), {"/opt/agy"})

    def test_a_second_waiting_run_of_the_key_at_that_time_names_the_first(self):
        first = self.add()
        with self.assertRaisesRegex(HubError, f"schedule {first['id']}"):
            self.add()
        with self.assertRaisesRegex(HubError, f"schedule {first['id']}"):
            self.add(key="abc-7")
        self.add(at="03:00")


class TickTest(ScheduleCase):
    def test_nothing_starts_before_its_time(self):
        self.add()
        self.assertEqual(self.tick(MIDNIGHT - timedelta(seconds=1)), [])
        self.assertEqual(self.launch.plans, [])

    def test_a_due_run_starts_once_in_the_repository_and_answers_to_the_owner(self):
        self.add(model="opus")
        self.tick(MIDNIGHT + timedelta(seconds=20))
        self.tick(MIDNIGHT + timedelta(minutes=1))
        (plan,) = self.launch.plans
        self.assertEqual((plan.orchestrator, plan.key, plan.cwd, plan.worktree, plan.model),
                         (OWNER, "ABC-7-1227-0000", self.root, False, "opus"))
        (row,) = schedule.listing(self.hub, over=True)
        self.assertIsNone(row["next_at"])
        self.assertEqual(row["run"]["name"], "shop-abc-7-1227-0000-claude")
        self.assertEqual(schedule.listing(self.hub), [])

    def test_the_brief_carries_the_task_and_how_to_work_alone(self):
        self.add()
        self.tick(MIDNIGHT)
        (text,) = self.launch.briefs
        self.assertIn("Run the load tests", text)
        self.assertIn("2026-12-27 00:00", text)
        self.assertIn(f"to={OWNER}", text)
        self.assertIn("hub_note", text)

    def test_code_work_gets_its_own_worktree(self):
        self.git_repository()
        self.add(worktree=True)
        self.tick(MIDNIGHT)
        self.assertEqual((self.launch.plans[0].worktree, self.launch.plans[0].cwd), (True, self.tmp / "shop-ABC-7-1227-0000"))

    def test_a_repeated_run_moves_to_its_next_day(self):
        self.add(every="day")
        self.tick(MIDNIGHT)
        (row,) = schedule.listing(self.hub)
        self.assertEqual(row["next_at"], (MIDNIGHT + timedelta(days=1)).isoformat())
        self.finish(row["last_run"])
        self.tick(MIDNIGHT + timedelta(days=1))
        self.assertEqual([p.key for p in self.launch.plans], ["ABC-7-1227-0000", "ABC-7-1228-0000"])

    def test_a_run_waits_while_its_last_one_still_works(self):
        self.add(every="day")
        self.tick(MIDNIGHT)
        self.tick(MIDNIGHT + timedelta(days=1))
        self.assertEqual(len(self.launch.plans), 1)
        self.assertIn("still works", schedule.listing(self.hub)[0]["outcome"])

    def test_a_refused_start_is_tried_again_until_it_is_too_late(self):
        self.add(late="1h")
        self.launch.error = resources.NoRoom("cannot start a worker: memory 2 GB")
        self.tick(MIDNIGHT)
        self.assertIn("memory 2 GB", schedule.listing(self.hub)[0]["outcome"])
        self.launch.error = None
        self.tick(MIDNIGHT + timedelta(minutes=59))
        self.assertEqual(len(self.launch.plans), 1)

    def test_a_run_that_is_too_late_is_missed_and_leaves_a_note_with_the_reason(self):
        self.add(late="1h")
        self.launch.error = resources.NoRoom("cannot start a worker: memory 2 GB")
        self.tick(MIDNIGHT)
        self.launch.error = None
        lines = self.tick(MIDNIGHT + timedelta(minutes=61))
        self.assertEqual(self.launch.plans, [])
        self.assertIn("missed", lines[0])
        (note,) = notes.find(self.hub, ["shop"])
        self.assertIn("ABC-7-1227-0000 did not run", note["title"])
        self.assertIn("memory 2 GB", note["text"])

    def test_a_machine_that_slept_through_says_so(self):
        self.add(every="day")
        self.tick(MIDNIGHT + timedelta(hours=9))
        self.assertIn("off or asleep", notes.find(self.hub, ["shop"])[0]["text"])
        self.assertEqual(schedule.listing(self.hub)[0]["next_at"], (MIDNIGHT + timedelta(days=1)).isoformat())

    def test_a_tick_that_died_after_the_launch_does_not_launch_twice(self):
        self.add()
        self.tick(MIDNIGHT)
        self.hub.db.execute("UPDATE schedules SET next_at = ?, last_run = NULL", (MIDNIGHT.isoformat(),))
        self.finish(1)
        self.tick(MIDNIGHT + timedelta(minutes=1))
        self.assertEqual(len(self.launch.plans), 1)
        self.assertEqual(schedule.listing(self.hub, over=True)[0]["last_run"], 1)

    def test_a_launch_that_died_before_its_worker_is_made_again(self):
        self.add()
        self.run_row("shop-abc-7-1227-0000-claude", "starting", MIDNIGHT, supervisor=2 ** 22 + 1)
        self.tick(MIDNIGHT + timedelta(minutes=2))
        self.assertEqual(len(self.launch.plans), 1)

    def test_a_launch_still_in_progress_is_neither_repeated_nor_taken_for_a_start(self):
        self.add()
        self.run_row("shop-abc-7-1227-0000-claude", "starting", MIDNIGHT, supervisor=os.getpid())
        self.tick(MIDNIGHT + timedelta(minutes=1))
        self.assertEqual(self.launch.plans, [])
        self.assertIn("still in progress", schedule.listing(self.hub)[0]["outcome"])

    def test_the_run_of_the_same_day_a_year_ago_does_not_count(self):
        self.add()
        self.run_row("shop-abc-7-1227-0000-claude", "exited", MIDNIGHT - timedelta(days=365), pid=1)
        self.tick(MIDNIGHT)
        self.assertEqual(len(self.launch.plans), 1)

    def test_a_run_cancelled_while_another_one_was_launched_does_not_start(self):
        self.add()
        second = self.add(key="ABC-8")

        def launch(h, plan):
            schedule.cancel(h, ME, second["id"])
            return self.launch(h, plan)

        self.now = MIDNIGHT
        schedule.tick(self.hub, launch)
        self.assertEqual(len(self.launch.plans), 1)

    def test_a_run_cancelled_during_its_own_launch_stays_in_sight(self):
        row = self.add()

        def launch(h, plan):
            schedule.cancel(h, ME, row["id"])
            return self.launch(h, plan)

        self.now = MIDNIGHT
        schedule.tick(self.hub, launch)
        self.assertEqual(schedule.get(self.hub, row["id"])["last_run"], 1)
        self.assertTrue(schedule.needs_awake(self.hub))

    def test_a_pid_from_before_the_restart_does_not_block_the_next_run(self):
        self.add(every="day")
        self.tick(MIDNIGHT)
        self.boot = MIDNIGHT + timedelta(hours=1)
        self.tick(MIDNIGHT + timedelta(days=1))
        self.assertEqual(len(self.launch.plans), 2)

    def test_a_missed_run_whose_note_cannot_be_left_is_still_settled(self):
        self.add()
        self.add(key="ABC-8")
        with patch.object(notes, "add", side_effect=HubError("database is busy")):
            lines = self.tick(MIDNIGHT + timedelta(hours=9))
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(schedule.missed(self.hub)), 2)

    def test_a_new_time_zone_keeps_the_moment_and_repeats_in_the_new_zone(self):
        self.add(every="day")
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        self.tick(MIDNIGHT)
        self.assertEqual(len(self.launch.plans), 1)
        self.assertEqual(schedule.listing(self.hub)[0]["next_at"], "2026-12-27T05:00:00+00:00")

    def test_the_hour_clocks_skip_does_not_lose_the_run(self):
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        self.now = datetime(2027, 3, 14, 5, 0, tzinfo=timezone.utc)
        self.assertEqual(self.add(at="02:30")["next_at"], "2027-03-14T07:30:00+00:00")

    def test_one_broken_schedule_does_not_hold_the_others(self):
        self.add()
        self.add(key="ABC-8")
        self.hub.db.execute("UPDATE schedules SET root = '/nowhere' WHERE key = 'ABC-7'")
        self.tick(MIDNIGHT)
        self.assertEqual([p.key for p in self.launch.plans], ["ABC-8-1227-0000"])

    def test_a_cancelled_run_does_not_start(self):
        row = self.add()
        schedule.cancel(self.hub, ME, row["id"])
        self.tick(MIDNIGHT)
        self.assertEqual(self.launch.plans, [])
        with self.assertRaisesRegex(HubError, "no waiting schedule"):
            schedule.cancel(self.hub, ME, row["id"])

    def test_a_run_started_by_hand_leaves_its_time_alone(self):
        row = self.add()
        schedule.run_now(self.hub, row["id"], self.launch)
        self.assertEqual(self.launch.plans[0].key, "ABC-7-1226-2000")
        self.assertEqual(schedule.listing(self.hub)[0]["next_at"], MIDNIGHT.isoformat())
        self.now += timedelta(minutes=5)
        with self.assertRaisesRegex(HubError, "still works"):
            schedule.run_now(self.hub, row["id"], self.launch)


class AwakeTest(ScheduleCase):
    def test_the_machine_stays_awake_from_shortly_before_the_run_to_its_end(self):
        self.add()
        self.assertFalse(schedule.needs_awake(self.hub))
        self.now = MIDNIGHT - timedelta(minutes=2)
        self.assertTrue(schedule.needs_awake(self.hub))
        self.tick(MIDNIGHT)
        self.now = MIDNIGHT + timedelta(hours=3)
        self.assertTrue(schedule.needs_awake(self.hub))
        self.finish(1)
        self.assertFalse(schedule.needs_awake(self.hub))


PMSET = """Scheduled power events:
 [0]  wake at 12/26/2026 23:58:00 by 'asf-schedule'
 [1]  wake at 12/28/2026 02:39:52 by 'com.apple.alarm.user-invisible-x'
 [2]  wake at 12/29/2026 02:58:00 by 'asf-schedule'
"""


class PowerTest(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.calls: list[list[str]] = []

    def run_(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        return 0, PMSET if argv[1:] == ["-g", "sched"] else ""

    def test_only_our_alarms_are_read(self):
        self.assertEqual(power.alarms(self.run_), {datetime(2026, 12, 26, 18, 58, tzinfo=timezone.utc),
                                                   datetime(2026, 12, 28, 21, 58, tzinfo=timezone.utc)})

    def test_alarms_follow_the_schedules(self):
        self.assertEqual(power.sync([MIDNIGHT, MIDNIGHT + timedelta(hours=1)], EVENING, self.run_), "")
        head = ["/usr/bin/sudo", "-n", "/usr/bin/pmset", "schedule"]
        self.assertEqual(self.calls[1:], [[*head, "cancel", "wake", "12/29/26 02:58:00", "asf-schedule"],
                                          [*head, "wake", "12/27/26 00:58:00", "asf-schedule"]])

    def test_a_run_that_is_about_to_start_needs_no_alarm(self):
        power.sync([EVENING + timedelta(minutes=1)], EVENING, self.run_)
        self.assertNotIn("wake", [argv[4] for argv in self.calls[1:] if len(argv) > 4 and argv[4] != "cancel"])

    def test_a_refused_alarm_is_reported(self):
        self.assertIn("a password", power.sync([MIDNIGHT + timedelta(hours=1)], EVENING,
                                               lambda argv: (0, "") if "-g" in argv else (1, "sudo: a password is required")))

    def test_the_rule_allows_nothing_but_our_alarms(self):
        rows = power.rule("ann").splitlines()
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertTrue(row.startswith("ann ALL=(root) NOPASSWD: /usr/bin/pmset schedule "))
            self.assertTrue(row.endswith(" asf-schedule"))
            self.assertNotIn("*", row)

    def test_the_rule_is_installed_from_the_command_itself_not_from_a_file(self):
        with patch.object(power, "RULE_FILE", self.tmp / "rule"):
            words = shlex.split(power.rule_command("ann"))
            subprocess.run(["sh", "-c", power.rule_command("ann").replace("sudo ", "")], check=True, timeout=20)
        self.assertEqual(words[:2], ["printf", "%s"])
        self.assertEqual((self.tmp / "rule").read_text(encoding="utf-8"), power.rule("ann"))
        self.assertEqual((self.tmp / "rule").stat().st_mode & 0o777, 0o440)

    def test_a_wake_in_the_repeated_hour_is_set_once(self):
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        due = datetime(2027, 11, 7, 7, 0, tzinfo=timezone.utc)
        shown = " [0]  wake at 11/07/2027 01:58:00 by 'asf-schedule'"
        power.sync([due], due - timedelta(hours=9), lambda argv: (self.calls.append(argv), (0, shown))[1])
        self.assertEqual(len(self.calls), 1)

    def test_the_cron_line_survives_spaces_and_brackets(self):
        path = "/usr/bin:/mnt/c/Program Files (x86)/x:/50%"
        with patch.dict(os.environ, {"PATH": path}), patch.object(power, "is_mac", lambda: False):
            line = power.install(self.tmp / "core dir")
        command = line.partition("* * * * * ")[2].replace("\\%", "%")
        self.assertNotRegex(line, r"(?<!\\)%")
        words = shlex.split(command)
        self.assertIn(f"PATH={path}", words)
        self.assertIn(f"ASF_HUB_DIR={self.tmp / 'hub'}", words)
        self.assertEqual(words[-3:], [">>", str(self.tmp / "hub" / "schedule.log"), "2>&1"])

    def test_the_timer_uses_the_marketplace_checkout_only_when_it_has_schedules(self):
        market = self.tmp / "claude" / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "agentic-sdd-flow"
        package = market / "scripts" / "asf_hub"
        package.mkdir(parents=True)
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "claude")}):
            self.assertIn("/core/scripts/asf-hub.py", plistlib.loads(power.agent(Path("/core")))["ProgramArguments"])
            (package / "schedule.py").write_text("", encoding="utf-8")
            self.assertIn(str(market / "scripts" / "asf-hub.py"), plistlib.loads(power.agent(Path("/core")))["ProgramArguments"])

    def test_the_agent_ticks_every_minute_and_catches_up_after_sleep(self):
        with patch.dict(os.environ, {"PATH": "/opt/bin:/usr/bin"}):
            plist = plistlib.loads(power.agent(Path("/core")))
        self.assertEqual(plist["StartCalendarInterval"], {})
        self.assertEqual(plist["ProgramArguments"][-2:], ["schedule", "tick"])
        self.assertTrue(plist["AbandonProcessGroup"])
        self.assertEqual(plist["EnvironmentVariables"]["PATH"], "/opt/bin:/usr/bin")


class CliTest(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.synced: list[list[datetime]] = []
        self.held: list[bool] = []
        rule = self.tmp / "rule"
        rule.touch()
        for name, value in {"sync": lambda due, now: self.synced.append(list(due)) or "", "is_mac": lambda: True,
                            "RULE_FILE": rule, "hold": lambda: self.held.append(True), "allowed": lambda *a: False, "alarms": lambda *a: set()}.items():
            fake = patch.object(power, name, value)
            fake.start()
            self.addCleanup(fake.stop)

    def cli(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([*argv])
        return code, out.getvalue() + err.getvalue()

    def test_plan_list_and_cancel(self):
        code, text = self.cli("schedule", "add", "--as", ME, "--at", "23:59", "--every", "day", "--key", "ABC-7",
                              "--project-dir", str(self.root), "--repo", str(self.root), "Run", "the", "tests")
        self.assertEqual(code, 0, text)
        self.assertIn("23:59", text)
        code, text = self.cli("schedule")
        self.assertIn("ABC-7", text)
        self.assertEqual(self.cli("schedule", "cancel", "1", "--as", ME)[0], 0)
        self.assertIn("nothing is scheduled", self.cli("schedule", "list")[1])
        for argv in (["schedule", "--all"], ["schedule", "list", "--all"]):
            self.assertIn("cancelled by", self.cli(*argv)[1])

    def test_a_tick_holds_the_mac_sets_the_alarms_and_leaves_its_mark(self):
        soon = datetime.now(timezone.utc).astimezone() + timedelta(minutes=2)
        schedule.add(Hub(), ME, f"{soon:%Y-%m-%d %H:%M}", "ABC-7", "Run it", self.root, self.root)
        self.assertIn("minute timer does not run", self.cli("schedule", "check")[1])
        code, text = self.cli("schedule", "tick")
        self.assertEqual((code, text), (0, ""))
        self.assertEqual((self.held, len(self.synced[-1])), ([True], 1))
        self.assertNotIn("minute timer does not run", self.cli("schedule", "check")[1])

    def test_a_tick_leaves_a_hub_of_an_older_plugin_alone(self):
        self.hub.db.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'")
        code, text = self.cli("schedule", "tick")
        self.assertEqual(code, 0)
        self.assertIn("older plugin", text)
        self.assertEqual(self.hub.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "3")

    def test_the_task_may_come_from_a_file(self):
        doc = self.tmp / "task.md"
        doc.write_text("Check the slot, then run k6", encoding="utf-8")
        code, text = self.cli("schedule", "add", "--as", ME, "--at", "23:59", "--key", "ABC-7", "--brief", str(doc),
                              "--project-dir", str(self.root), "--repo", str(self.root))
        self.assertEqual(code, 0, text)
        self.assertEqual(schedule.listing(self.hub)[0]["task"], "Check the slot, then run k6")

    def test_the_brief_of_the_hub_names_what_waits_and_what_was_missed(self):
        self.add()
        self.assertIn("ABC-7 2026-12-27 00:00", "\n".join(brief.lines(brief.collect(self.hub))))
        self.tick(MIDNIGHT + timedelta(hours=9))
        self.assertIn("missed", "\n".join(brief.lines(brief.collect(self.hub))))
        self.assertNotIn("ABC-7", "\n".join(brief.lines(brief.collect(self.hub, ["other"]))))


class DocsTest(unittest.TestCase):
    def test_the_skill_and_the_docs_name_only_actions_that_exist(self):
        for doc in ("plugins/agentic-sdd-flow/skills/night-run/SKILL.md", "docs/night-runs.md", "docs/night-runs.ru.md"):
            text = (Path(_paths.REPO_ROOT) / doc).read_text(encoding="utf-8")
            self.assertEqual(set(re.findall(r"asf-hub schedule ([a-z]+)", text)) - set(schedule_cli.VERBS), set(), doc)


if __name__ == "__main__":
    unittest.main()
