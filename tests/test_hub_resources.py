"""Resource guard: machine probe, worker capacity and the start gate."""
from __future__ import annotations

import io
import json
import os
import signal
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
import asf_config
from asf_hub import cli, dispatch, resources
from asf_hub.store import HubError
from test_hub_dispatch import CONV, ORCH, WORKER, Base, FakeRunner, FakeSpawner

GB = 1024 ** 3
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
BOOT = NOW - timedelta(hours=2)
MEMINFO = "MemTotal:       32768000 kB\nMemFree:         1000000 kB\nMemAvailable:   16384000 kB\n"


def snap(available_gb: float = 30.0, total_gb: float = 36.0, cpus: int = 14, load: float = 2.0,
         boot: datetime | None = BOOT) -> resources.Snapshot:
    return resources.Snapshot(total=int(total_gb * GB), available=int(available_gb * GB), cpus=cpus, load=load,
                              boot=boot)


def started(minutes_ago: float) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


class ProbeTest(unittest.TestCase):
    def test_macos_reads_free_share_from_the_kernel_memory_level(self):
        values = {"hw.memsize": "38654705664", "kern.memorystatus_level": "42",
                  "kern.boottime": "{ sec = 1766404800, usec = 5 } Mon Dec 22 12:00:00 2025"}
        s = resources.probe(system="darwin", sysctl=values.get, read=lambda _p: None,
                            loadavg=lambda: (25.3, 26.9, 26.0), cpus=lambda: 14)
        self.assertEqual(s.total, 38654705664)
        self.assertEqual(s.available, 38654705664 * 42 // 100)
        self.assertEqual(s.load, 26.9)
        self.assertEqual(s.cpus, 14)
        self.assertEqual(s.boot, datetime.fromtimestamp(1766404800, timezone.utc))

    def test_linux_reads_mem_available_and_boot_time(self):
        files = {"/proc/meminfo": MEMINFO, "/proc/stat": "cpu  1 2 3\nbtime 1766404800\n"}
        s = resources.probe(system="linux", sysctl=lambda _k: None, read=files.get,
                            loadavg=lambda: (1.0, 0.5, 0.2), cpus=lambda: 8)
        self.assertEqual(s.total, 32768000 * 1024)
        self.assertEqual(s.available, 16384000 * 1024)
        self.assertEqual(s.load, 1.0)
        self.assertEqual(s.boot, datetime.fromtimestamp(1766404800, timezone.utc))

    def test_unreadable_machine_gives_empty_fields(self):
        def no_load():
            raise OSError("no load average")

        s = resources.probe(system="darwin", sysctl=lambda _k: None, read=lambda _p: None, loadavg=no_load,
                            cpus=lambda: None)
        self.assertEqual((s.total, s.available, s.cpus, s.load, s.boot), (None, None, None, None, None))


class SettingsTest(unittest.TestCase):
    def test_missing_keys_take_the_defaults(self):
        s = resources.settings({"resources": {"workerMemoryGB": 8}})
        self.assertEqual(s["workerMemoryGB"], 8)
        self.assertEqual(s["workerCpus"], 3)
        self.assertEqual(s["reserveMemory"], 0.25)

    def test_no_orchestration_block_takes_every_default(self):
        self.assertEqual(resources.settings(None)["workerMemoryGB"], 6)

    def test_the_project_config_carries_the_block(self):
        orch = asf_config.orchestration_config({"orchestration": {"resources": {"maxWorkers": 2}}})
        self.assertEqual(resources.settings(orch)["maxWorkers"], 2)
        self.assertEqual(resources.settings(asf_config.orchestration_config({"orchestration": {}}))["maxWorkers"],
                         None)


RESOLVE = _paths.load_module("resolve_resources", os.path.join(_paths.CORE_BIN, "resolve.py"))


class ResolveCheckTest(unittest.TestCase):
    def test_the_config_knows_every_resource_key(self):
        self.assertEqual(set(asf_config.RESOURCE_KEYS), set(resources.DEFAULTS))

    def test_good_values_pass(self):
        self.assertEqual(RESOLVE.check_orchestration({"resources": {
            "workerMemoryGB": 8, "workerCpus": 2.5, "reserveMemory": 0.3, "maxWorkers": 2, "warmup": "15m",
            "pauseBelow": 0.1, "resumeAbove": 0.25, "guardInterval": 10, "guardCooldown": 30, "nice": 5}}), [])
        self.assertEqual(RESOLVE.check_orchestration({"resources": {"maxWorkers": None}}), [])

    def test_bad_values_are_named(self):
        cases = {
            "workerMemoryGB": (0, "orchestration.resources.workerMemoryGB must be a number above 0"),
            "reserveMemory": (1.5, "orchestration.resources.reserveMemory must be a number from 0 to 0.9"),
            "maxWorkers": (0, "orchestration.resources.maxWorkers must be a whole number from 1 or null"),
            "warmup": ("soon", "orchestration.resources.warmup must look like 10m"),
            "nice": (30, "orchestration.resources.nice must be a whole number from 0 to 19"),
        }
        for key, (value, message) in cases.items():
            with self.subTest(key=key):
                self.assertIn(message, RESOLVE.check_orchestration({"resources": {key: value}}))
        self.assertIn("orchestration.resources.pauseBelow must be below resumeAbove",
                      RESOLVE.check_orchestration({"resources": {"pauseBelow": 0.3, "resumeAbove": 0.2}}))
        unknown = RESOLVE.check_orchestration({"resources": {"often": 1}})
        self.assertTrue(any("orchestration.resources" in e and "often" in e for e in unknown), unknown)


class DecideTest(unittest.TestCase):
    S = resources.settings(None)

    def decide(self, share, me, running, paused=(), since=None):
        return resources.decide(share, me, list(running), list(paused), self.S, since)

    def test_low_memory_pauses_the_youngest_running_worker(self):
        self.assertEqual(self.decide(0.05, 3, [1, 2, 3]), "pause")
        self.assertIsNone(self.decide(0.05, 2, [1, 2, 3]))

    def test_the_last_running_worker_is_never_paused(self):
        self.assertIsNone(self.decide(0.02, 1, [1]))

    def test_one_action_per_cooldown(self):
        self.assertIsNone(self.decide(0.05, 3, [1, 2, 3], since=10))
        self.assertEqual(self.decide(0.05, 3, [1, 2, 3], since=61), "pause")

    def test_enough_memory_pauses_nobody(self):
        self.assertIsNone(self.decide(0.15, 3, [1, 2, 3]))

    def test_memory_back_resumes_the_oldest_paused_first(self):
        self.assertEqual(self.decide(0.25, 2, [1], paused=[2, 3]), "resume")
        self.assertIsNone(self.decide(0.25, 3, [1], paused=[2, 3]))

    def test_memory_between_the_thresholds_keeps_the_pause(self):
        self.assertIsNone(self.decide(0.15, 2, [1], paused=[2]))

    def test_a_paused_worker_resumes_when_nobody_else_runs(self):
        self.assertEqual(self.decide(0.05, 2, [], paused=[2], since=1), "resume")

    def test_unknown_memory_resumes_and_never_pauses(self):
        self.assertEqual(self.decide(None, 2, [1], paused=[2]), "resume")
        self.assertIsNone(self.decide(None, 3, [1, 2, 3]))


class CapacityTest(unittest.TestCase):
    def cap(self, s: resources.Snapshot, live: list[datetime] | None = None, **over) -> resources.Capacity:
        return resources.capacity(s, live or [], resources.settings({"resources": over}), NOW)

    def test_an_idle_machine_is_limited_by_the_worker_limit(self):
        c = self.cap(snap())
        self.assertEqual(c.limit, 3)
        self.assertEqual(c.slots, 3)

    def test_memory_keeps_the_reserve_free(self):
        c = self.cap(snap(available_gb=20.0))
        self.assertEqual(c.by_memory, 1)
        self.assertEqual(c.slots, 1)

    def test_a_starting_worker_counts_at_its_full_estimate(self):
        c = self.cap(snap(available_gb=21.0), live=[started(2)])
        self.assertEqual(c.warming, 1)
        self.assertEqual(c.by_memory, 1)

    def test_a_worker_past_its_warmup_counts_by_what_it_uses(self):
        c = self.cap(snap(available_gb=21.0), live=[started(30)])
        self.assertEqual(c.warming, 0)
        self.assertEqual(c.by_memory, 2)

    def test_high_load_leaves_no_cpu_room(self):
        c = self.cap(snap(load=25.3))
        self.assertEqual(c.by_cpu, 0)
        self.assertEqual(c.slots, 0)

    def test_cpu_room_is_shared_out_per_worker(self):
        c = self.cap(snap(load=2.0))
        self.assertEqual(c.by_cpu, 3)

    def test_live_workers_count_against_the_limit(self):
        c = self.cap(snap(), live=[started(30), started(40), started(50)])
        self.assertEqual(c.by_limit, 0)
        self.assertEqual(c.slots, 0)

    def test_runs_from_before_the_boot_are_not_live(self):
        c = self.cap(snap(), live=[BOOT - timedelta(minutes=5)])
        self.assertEqual(c.live, 0)

    def test_the_configured_limit_wins_over_the_derived_one(self):
        self.assertEqual(self.cap(snap(), maxWorkers=1).slots, 1)

    def test_an_unknown_machine_is_limited_only_by_the_worker_limit(self):
        c = self.cap(resources.Snapshot(None, None, None, None, None))
        self.assertIsNone(c.by_memory)
        self.assertIsNone(c.by_cpu)
        self.assertEqual(c.slots, 2)

    def test_the_reason_names_every_limit_with_its_numbers(self):
        text = self.cap(snap(available_gb=15.0, load=25.3), live=[started(30)]).reason()
        self.assertIn("memory 15.0 GB free of 36.0", text)
        self.assertIn("load 25.3 on 14 cores", text)
        self.assertIn("1 live of 3", text)


class AdmitTest(unittest.TestCase):
    def test_no_room_raises_with_the_numbers_and_the_override(self):
        c = resources.capacity(snap(load=25.3), [], resources.settings(None), NOW)
        with self.assertRaises(resources.NoRoom) as ctx:
            resources.admit(c)
        self.assertIsInstance(ctx.exception, HubError)
        self.assertIn("cannot start a worker", str(ctx.exception))
        self.assertIn("--ignore-resources", str(ctx.exception))

    def test_room_passes(self):
        resources.admit(resources.capacity(snap(), [], resources.settings(None), NOW))


class GateTest(Base):
    def setUp(self):
        super().setUp()
        on = patch.dict(os.environ, {resources.SWITCH: "on"})
        on.start()
        self.addCleanup(on.stop)
        alive = patch.object(dispatch, "is_alive", lambda pid: bool(pid))
        alive.start()
        self.addCleanup(alive.stop)

    def launch(self, probe, key: str = "ABC-7", **kw) -> dict:
        return dispatch.dispatch(self.hub, self.plan(no_worktree=True, key=key), runner=FakeRunner(),
                                 spawner=FakeSpawner(), probe=probe, **kw)

    def test_dispatch_refuses_when_nothing_fits_and_takes_no_lock(self):
        with self.assertRaisesRegex(resources.NoRoom, "load 25.3 on 14 cores"):
            self.launch(lambda: snap(load=25.3, boot=None))
        self.assertEqual(self.hub.locks(), [])
        self.assertEqual(dispatch.runs(self.hub), [])

    def test_dispatch_starts_when_a_worker_fits(self):
        self.assertEqual(self.launch(lambda: snap(boot=None))["state"], "starting")

    def test_ignore_resources_starts_anyway(self):
        self.assertEqual(self.launch(lambda: snap(load=25.3, boot=None), ignore_resources=True)["state"], "starting")

    def test_the_switch_off_skips_the_gate(self):
        with patch.dict(os.environ, {resources.SWITCH: "off"}):
            self.assertEqual(self.launch(lambda: snap(load=25.3, boot=None))["state"], "starting")

    def test_a_just_started_worker_takes_its_share_of_the_room(self):
        self.launch(lambda: snap(available_gb=20.0, boot=None))
        with self.assertRaisesRegex(resources.NoRoom, "1 starting"):
            self.launch(lambda: snap(available_gb=20.0, boot=None), key="ABC-8")

    def test_a_replaced_run_is_not_counted(self):
        first = self.launch(lambda: snap(boot=None))
        self.hub.db.execute("UPDATE runs SET started_at = ? WHERE id = ?",
                            ((self.clock() - timedelta(hours=1)).isoformat(), first["id"]))
        self.orch["resources"] = {"maxWorkers": 1}
        p = self.plan(no_worktree=True, key="ABC-8")
        with self.assertRaisesRegex(resources.NoRoom, "1 live of 1"):
            dispatch.dispatch(self.hub, p, runner=FakeRunner(), spawner=FakeSpawner(), probe=lambda: snap(boot=None))
        out = dispatch.dispatch(self.hub, p, runner=FakeRunner(), spawner=FakeSpawner(), probe=lambda: snap(boot=None),
                                replaces=first["id"])
        self.assertEqual(out["state"], "starting")

    def test_tell_does_not_resume_a_worker_when_nothing_fits(self):
        run = self.launch(lambda: snap(boot=None))
        Path(run["log"]).parent.mkdir(parents=True, exist_ok=True)
        Path(run["log"]).write_text(json.dumps({"session_id": CONV}) + "\n", encoding="utf-8")
        self.hub.db.execute("UPDATE runs SET state = 'exited', exit_code = 0 WHERE id = ?", (run["id"],))
        with self.assertRaises(resources.NoRoom):
            dispatch.tell(self.hub, WORKER, ORCH, "again", spawner=FakeSpawner(), probe=lambda: snap(load=25.3, boot=None))
        self.assertEqual(len(dispatch.runs(self.hub)), 1)
        out = dispatch.tell(self.hub, WORKER, ORCH, "again", spawner=FakeSpawner(), probe=lambda: snap(boot=None))
        self.assertEqual(out["how"], "resume")

    def test_tell_to_a_running_worker_is_a_message_and_needs_no_room(self):
        self.launch(lambda: snap(boot=None))
        out = dispatch.tell(self.hub, WORKER, ORCH, "note", spawner=FakeSpawner(), probe=lambda: snap(load=99.0, boot=None))
        self.assertEqual(out["how"], "message")

    def test_room_lists_live_workers_started_since_boot(self):
        self.launch(lambda: snap(boot=None))
        cap = dispatch.room(self.hub, resources.settings(None), probe=lambda: snap(boot=None))
        self.assertEqual((cap.live, cap.warming), (1, 1))


class GuardTest(Base):
    def setUp(self):
        super().setUp()
        alive = patch.object(dispatch, "is_alive", lambda pid: bool(pid))
        alive.start()
        self.addCleanup(alive.stop)
        self.signals: list[tuple[int, int]] = []

    def launch(self, key: str, pid: int, minutes_ago: float) -> dict:
        run = dispatch.dispatch(self.hub, self.plan(no_worktree=True, key=key, name=f"acme-{key.lower()}-claude"),
                                runner=FakeRunner(), spawner=FakeSpawner(pid=pid + 1000))
        self.hub.db.execute("UPDATE runs SET pid = ?, state = 'running', started_at = ? WHERE id = ?",
                            (pid, (self.clock() - timedelta(minutes=minutes_ago)).isoformat(), run["id"]))
        return dispatch.run_row(self.hub, run["id"])

    def tick(self, run: dict, free: float, tree=None):
        return dispatch.guard_tick(self.hub, run["id"], resources.settings(None),
                                   probe=lambda: snap(available_gb=36.0 * free, boot=None),
                                   tree=tree or (lambda pid: [pid, pid + 1]),
                                   send=lambda pid, sig: self.signals.append((pid, sig)))

    def test_low_memory_stops_the_youngest_worker_tree_and_alerts_its_orchestrator(self):
        old, young = self.launch("ABC-1", 101, 30), self.launch("ABC-2", 202, 5)
        self.assertIsNone(self.tick(old, 0.05))
        self.assertEqual(self.tick(young, 0.05), "pause")
        self.assertEqual(self.signals, [(202, signal.SIGSTOP), (203, signal.SIGSTOP)])
        self.assertEqual(dispatch.paused_pids(young["id"]), [202, 203])
        alert = [m for m in self.hub.read_personal(ORCH) if m["kind"] == "alert"][-1]
        self.assertIn("paused acme-abc-2-claude", alert["text"])
        self.assertIn("5% free", alert["text"])

    def test_memory_back_continues_the_recorded_processes_and_tells_the_orchestrator(self):
        old, young = self.launch("ABC-1", 101, 30), self.launch("ABC-2", 202, 5)
        self.tick(young, 0.05)
        self.signals.clear()
        (dispatch.paused_dir() / ".last").touch()
        os.utime(dispatch.paused_dir() / ".last", (0, 0))
        self.assertEqual(self.tick(young, 0.5, tree=lambda pid: [pid]), "resume")
        self.assertEqual(self.signals, [(202, signal.SIGCONT), (203, signal.SIGCONT)])
        self.assertEqual(dispatch.paused_pids(young["id"]), [])
        self.assertIn("resumed acme-abc-2-claude", self.hub.read_personal(ORCH)[-1]["text"])

    def test_a_run_from_before_the_boot_is_not_counted_as_an_older_worker(self):
        stale, young = self.launch("ABC-1", 101, 600), self.launch("ABC-2", 202, 5)
        boot = self.clock() - timedelta(hours=1)
        got = dispatch.guard_tick(self.hub, young["id"], resources.settings(None),
                                  probe=lambda: snap(available_gb=1.0, boot=boot), tree=lambda pid: [pid],
                                  send=lambda pid, sig: self.signals.append((pid, sig)))
        self.assertIsNone(got)
        self.assertEqual(self.signals, [])
        self.assertTrue(stale["started_at"] < boot.isoformat())

    def test_release_continues_a_paused_run_and_forgets_it(self):
        young = self.launch("ABC-2", 202, 5)
        self.launch("ABC-1", 101, 30)
        self.tick(young, 0.05)
        sent = []
        dispatch.release_pause(young["id"], send=lambda pid, sig: sent.append((pid, sig)))
        self.assertEqual(sent, [(202, signal.SIGCONT), (203, signal.SIGCONT)])
        self.assertEqual(dispatch.paused_pids(young["id"]), [])

    def test_stop_continues_a_paused_worker_so_it_can_exit(self):
        young = self.launch("ABC-2", 202, 5)
        self.launch("ABC-1", 101, 30)
        self.tick(young, 0.05)
        killed = []
        with patch.object(dispatch.os, "kill", lambda pid, sig: killed.append((pid, sig))):
            dispatch.stop(self.hub, "acme-abc-2-claude", ORCH, killer=lambda *a: killed.append(a))
        self.assertEqual(killed, [(202, signal.SIGTERM), (202, signal.SIGCONT), (203, signal.SIGCONT)])

    def test_process_tree_walks_every_descendant(self):
        ps = "  1     0\n 10     1\n 11    10\n 12    11\n 20     1\n"
        self.assertEqual(dispatch.process_tree(10, lambda: ps), [10, 11, 12])

    def test_worker_env_keeps_msbuild_nodes_from_lingering(self):
        self.assertEqual(dispatch.worker_env(WORKER)["MSBUILDDISABLENODEREUSE"], "1")


class SuperviseGuardTest(Base):
    def start(self, script: str) -> dict:
        run = dispatch.dispatch(self.hub, self.plan(no_worktree=True), runner=FakeRunner(), spawner=FakeSpawner())
        self.hub.db.execute("UPDATE runs SET argv = ? WHERE id = ?",
                            (json.dumps([sys.executable, "-c", script]), run["id"]))
        return run

    def test_a_guarded_supervisor_watches_its_run_until_the_worker_exits(self):
        seen, stopped = [], []

        def starter(run_id, limits):
            seen.append((run_id, limits["pauseBelow"]))
            return lambda: stopped.append(run_id)

        run = self.start("print('working')")
        with patch.dict(os.environ, {resources.SWITCH: "on"}):
            dispatch.supervise(self.hub, run["id"], guard=starter)
        self.assertEqual(seen, [(run["id"], 0.10)])
        self.assertEqual(stopped, [run["id"]])

    def test_the_switch_off_starts_no_guard(self):
        seen = []
        run = self.start("print('working')")
        dispatch.supervise(self.hub, run["id"], guard=lambda *a: seen.append(a) or (lambda: None))
        self.assertEqual(seen, [])

    def test_the_guard_thread_ticks_and_releases_the_pause_when_stopped(self):
        ticks, released = [], []
        stop = dispatch.start_guard(7, {**resources.settings(None), "guardInterval": 0.01},
                                    tick=lambda h, run_id, limits: ticks.append(run_id),
                                    hub_factory=lambda: self.hub, release=released.append, close=False)
        deadline = time.time() + 2
        while not ticks and time.time() < deadline:
            time.sleep(0.01)
        stop()
        self.assertIn(7, ticks)
        self.assertEqual(released, [7])

    def test_lower_priority_renices_by_the_configured_step(self):
        calls = []
        dispatch.lower_priority({"nice": 10}, renice=calls.append)
        dispatch.lower_priority({"nice": 0}, renice=calls.append)
        self.assertEqual(calls, [10])


class CliGateTest(Base):
    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_capacity_prints_the_slots_and_every_limit(self):
        with patch.object(resources, "probe", lambda: snap(load=25.3, boot=None)), \
                patch.dict(os.environ, {resources.SWITCH: "on"}):
            code, out, _ = self.run_cli("capacity", "--project-dir", str(self.root), "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["slots"], data["byCpu"], data["limit"], data["enabled"]), (0, 0, 3, True))

    def test_no_room_exits_with_code_4_and_the_reason(self):
        def refuse(*_a, **_k):
            raise resources.NoRoom("cannot start a worker: memory 3.0 GB free of 36.0")

        with patch.object(dispatch, "tell", refuse):
            code, _, err = self.run_cli("tell", WORKER, "--as", ORCH, "again")
        self.assertEqual(code, 4)
        self.assertIn("cannot start a worker", err)


if __name__ == "__main__":
    unittest.main()
