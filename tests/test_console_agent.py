"""asf-console: the agent of another computer and the connection to it."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from _console_net import Computer, origin
from asf_console import remote
from asf_console.agent import PROTOCOL, Agent, Journal, serve
from asf_console.hosts import HostConfig
from asf_console.link import Disconnected, Link
from asf_console.remote import RemoteHost
from asf_hub.resources import NoRoom
from asf_hub.store import BUSY, HubError


class FakeHost:
    def __init__(self, config: HostConfig):
        self.config = config
        self.calls: list[tuple[str, dict]] = []
        self.already: dict | None = None
        self.error: Exception | None = None
        self.gate = threading.Event()
        self.gate.set()

    def __getattr__(self, name: str):
        def call(**params):
            self.calls.append((name, params))
            self.gate.wait(5)
            if self.error:
                raise self.error
            return {"did": name, **params}
        return call

    def done_since(self, method: str, params: dict, since: float) -> dict | None:
        return self.already


class JournalCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "agent.db"
        self.agent = self.make()

    def make(self) -> Agent:
        agent = Agent(Journal(self.path), {"core": "0.14.0"}, FakeHost)
        agent.answer(self.hello())
        return agent

    def hello(self, protocol: int = PROTOCOL) -> dict:
        return {"id": "h", "method": "hello", "params": {"protocol": protocol, "name": "pc", "tools": ["claude"],
                                                         "projects": {"acme": "~/acme"}}}


class AgentTest(JournalCase):
    def test_hello_names_the_machine_and_tells_the_versions(self):
        got = self.agent.answer(self.hello())
        self.assertEqual(got, {"id": "h", "ok": True, "result": {"protocol": PROTOCOL, "core": "0.14.0"}})
        self.assertEqual((self.agent.host.config.name, self.agent.host.config.projects),
                         ("pc", {"acme": Path.home() / "acme"}))

    def test_nothing_is_done_before_hello_or_for_another_protocol(self):
        agent = Agent(Journal(self.path), {}, FakeHost)
        agent.answer(self.hello(protocol=PROTOCOL + 1))
        got = agent.answer({"id": "1", "method": "state", "params": {}})
        self.assertEqual((got["ok"], got["error"]), (False, "say hello first"))

    def test_a_repeated_action_is_done_once(self):
        request = {"id": "r-1", "method": "stop", "params": {"worker": "w"}}
        first = self.agent.answer(request)
        again = self.make()  # the connection broke, a new agent answers
        self.assertEqual((again.answer(request), again.host.calls), (first, []))

    def test_a_refusal_is_repeated_too(self):
        self.agent.host.error = HubError("w is not running")
        request = {"id": "r-1", "method": "stop", "params": {"worker": "w"}}
        self.assertEqual(self.agent.answer(request)["error"], "w is not running")
        self.assertEqual(self.make().answer(request)["error"], "w is not running")

    def test_an_action_broken_off_midway_is_looked_up_and_only_then_done_again(self):
        Journal(self.path).begin("r-1", "dispatch")
        with patch("asf_console.agent.dispatch.is_alive", return_value=False), \
                patch("asf_console.agent.os.getpid", return_value=-1):
            agent = self.make()
            agent.host.already = {"name": "w-pc"}
            got = agent.answer({"id": "r-1", "method": "dispatch", "params": {"name": "w-pc"}})
            self.assertEqual((got["result"], agent.host.calls), ({"name": "w-pc"}, []))
            Journal(self.path).begin("r-2", "dispatch")
            agent = self.make()
            with patch("asf_console.agent.os.getpid", return_value=-2):
                agent.answer({"id": "r-2", "method": "dispatch", "params": {"name": "w-pc", "reuse": False}})
            self.assertEqual(agent.host.calls, [("dispatch", {"name": "w-pc", "reuse": False})])

    def test_a_repeat_waits_for_the_first_one_that_is_still_at_work(self):
        self.agent.host.gate.clear()
        request = {"id": "r-1", "method": "stop", "params": {"worker": "w"}}
        got: list[dict] = []
        threads = [threading.Thread(target=lambda: got.append(self.agent.answer(request))) for _ in range(2)]
        for thread in threads:
            thread.start()
        time.sleep(0.2)
        self.agent.host.gate.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual((len(got), got[0] == got[1], len(self.agent.host.calls)), (2, True, 1))

    def test_lines_are_answered_and_rubbish_is_skipped(self):
        sink = io.StringIO()
        source = ["rubbish\n", "[1]\n", json.dumps(self.hello()) + "\n"]
        serve(source, sink, Agent(Journal(self.path), {}, FakeHost))
        self.assertEqual([json.loads(line)["id"] for line in sink.getvalue().splitlines()], ["h"])

    def test_a_busy_database_is_not_the_answer_for_good(self):
        self.agent.host.error = HubError(BUSY)
        request = {"id": "r-1", "method": "post", "params": {"to": "w"}}
        self.assertEqual(self.agent.answer(request)["kind"], "later")
        self.agent.host.error = None
        self.assertTrue(self.agent.answer(request)["ok"])

    def test_half_an_emoji_does_not_silence_the_answer(self):
        self.agent.host.config = None
        sink = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        source = [json.dumps({"id": "1", "method": "state", "params": {"text": "\ud83d"}}) + "\n"]
        serve(source, sink, self.agent)
        self.assertEqual(json.loads(sink.buffer.getvalue())["result"]["text"], "\ud83d")

    def test_an_unknown_method_and_a_secret_in_an_error(self):
        self.assertIn("no method", self.agent.answer({"id": "1", "method": "done_since", "params": {}})["error"])
        self.agent.host.error = HubError("https://bob:hunter2@example.com is gone")
        self.assertNotIn("hunter2", self.agent.answer({"id": "2", "method": "state", "params": {}})["error"])


def talker(code: str) -> list[str]:
    """A far side in a line of Python: `line` is the request, `say` answers it."""
    body = ("import json,sys,time\nsys.stdin.readline()\ndef say(r,**k): print(json.dumps({'id':r['id'],**k}),flush=True)\n"
            f"for raw in sys.stdin:\n r=json.loads(raw)\n {code}")
    return [sys.executable, "-c", body]


class LinkTest(unittest.TestCase):
    def link(self, code: str) -> Link:
        link = Link("pc", talker(code), "start")
        self.addCleanup(link.close)
        return link

    def test_answers_find_their_requests_in_any_order(self):
        link = self.link("held=globals().setdefault('held',[]); held.append(r)\n if len(held)==2:\n"
                         "  for one in reversed(held): say(one,ok=True,result=one['method'])")
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(link.call, "1", "slow", {}, 5)
            second = pool.submit(link.call, "2", "quick", {}, 5)
            self.assertEqual((first.result(), second.result()), ("slow", "quick"))

    def test_errors_keep_their_kind(self):
        link = self.link("say(r,ok=False,error='full',kind='room')")
        with self.assertRaisesRegex(NoRoom, "full"):
            link.call("1", "dispatch", {}, 5)

    def test_words_of_the_login_shell_are_skipped_and_the_last_ones_explain_the_end(self):
        link = self.link("print('Welcome'); print('Permission denied',file=sys.stderr); sys.exit(255)")
        with self.assertRaisesRegex(Disconnected, "pc ended: .*(Permission denied|Welcome)") as caught:
            link.call("1", "state", {}, 5)
        self.assertTrue(caught.exception.sent)

    def test_one_slow_answer_does_not_end_a_connection_that_answers_others(self):
        link = self.link("(say(r,ok=True,result=1) if r['method']=='quick' else None)")
        slow: list[Exception] = []

        def ask() -> None:
            try:
                link.call("1", "slow", {}, 0.5)
            except Disconnected as exc:
                slow.append(exc)

        thread = threading.Thread(target=ask)
        thread.start()
        time.sleep(0.2)
        self.assertEqual(link.call("2", "quick", {}, 5), 1)
        thread.join(5)
        self.assertEqual((len(slow), link.alive), (1, True))

    def test_a_late_answer_is_not_given_as_the_reason_of_the_end(self):
        link = self.link("(say({'id':'old'},ok=True,result='private text'),sys.exit(1))")
        with self.assertRaises(Disconnected) as caught:
            link.call("1", "state", {}, 5)
        self.assertNotIn("private", str(caught.exception))

    def test_a_silent_computer_ends_the_connection(self):
        link = self.link("pass")
        with self.assertRaisesRegex(Disconnected, "did not answer"):
            link.call("1", "state", {}, 0.1)
        self.assertFalse(link.alive)

    def test_a_missing_program_is_a_broken_connection(self):
        with self.assertRaises(Disconnected):
            Link("pc", ["/nowhere/ssh"], "x")


class FakeLink:
    """Follows a script: each step is a result, an exception, or None for the hello."""

    def __init__(self, steps: list):
        self.steps, self.asked, self.alive, self.reason = steps, [], True, ""

    def call(self, request: str, method: str, params: dict, timeout: float):
        if method == "hello":
            return {"protocol": PROTOCOL}
        self.asked.append((request, method))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            self.alive = not isinstance(step, Disconnected)
            raise step
        return step

    def close(self, reason: str = "") -> None:
        self.alive = False


class RemoteTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.tries = 0

    def remote(self, *links) -> RemoteHost:
        left = list(links)

        def connect(_config: HostConfig):
            self.tries += 1
            link = left.pop(0) if left else Disconnected("no route to pc")
            if isinstance(link, Exception):
                raise link
            return link

        def sleep(seconds: float) -> None:
            self.now += seconds

        return RemoteHost(HostConfig("pc", ssh=("ssh", "pc")), connect=connect, sleep=sleep, clock=lambda: self.now)

    def test_an_action_cut_off_is_repeated_under_the_same_number(self):
        first, second = FakeLink([Disconnected("cut", sent=True)]), FakeLink([{"how": "message"}])
        host = self.remote(first, Disconnected("still down"), second)
        self.assertEqual(host.tell(worker="w", text="hi"), {"how": "message"})
        self.assertEqual(first.asked, second.asked)

    def test_an_action_whose_end_is_unknown_says_so(self):
        host = self.remote(FakeLink([Disconnected("cut", sent=True)]))
        with self.assertRaisesRegex(Disconnected, "not known") as caught:
            host.stop(worker="w")
        self.assertTrue(caught.exception.sent)

    def test_an_action_on_an_unreachable_computer_fails_at_once(self):
        host = self.remote()
        with self.assertRaisesRegex(Disconnected, "no route") as caught:
            host.stop(worker="w")
        self.assertEqual((self.now, caught.exception.sent), (0.0, False))

    def test_reads_wait_longer_after_each_failure_and_say_the_last_reason(self):
        host = self.remote()
        at = []
        for second in range(140):
            self.now, before = float(second), self.tries
            with self.assertRaisesRegex(Disconnected, "no route"):
                host.state()
            if self.tries > before:
                at.append(second)
        self.assertEqual(at, [0, 5, 15, 35, 75, 135])

    def test_a_connection_that_ends_at_once_says_its_own_reason(self):
        link = FakeLink([{"workers": []}])
        host = self.remote(Disconnected("an old reason"), link)
        with self.assertRaises(Disconnected):
            host.state()
        self.now = 60.0
        host.state()
        link.alive, link.reason = False, "the connection to pc ended: reboot"
        with self.assertRaisesRegex(Disconnected, "reboot"):
            host.state()

    def test_an_action_does_not_wait_for_the_pause(self):
        host = self.remote(Disconnected("down"), FakeLink([{"state": "stopped"}]))
        with self.assertRaises(Disconnected):
            host.state()
        self.assertEqual(host.stop(worker="w"), {"state": "stopped"})

    def test_ssh_never_asks_for_a_password(self):
        config = HostConfig("pc", ssh=("ssh", "-i", "~/.ssh/key", "user@pc"), shell="exec wsl.exe --")
        argv = remote.command(config)
        self.assertEqual((argv[0], argv[-1]), ("ssh", "exec wsl.exe -- bash -ls"))
        self.assertIn("BatchMode=yes", argv)
        self.assertIn(str(Path.home() / ".ssh" / "key"), argv)


class ProcessTest(unittest.TestCase):
    """The real agent in another process, started through a login shell."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def computer(self, **kw) -> Computer:
        computer = Computer(self.tmp, "pc", origin(self.tmp), **kw)
        self.addCleanup(computer.kill_workers)
        return computer

    def test_launch_read_and_stop_with_a_talkative_profile(self):
        computer = self.computer(noise="echo Welcome to pc; echo '{\"id\": 1}'\n")
        host = RemoteHost(computer.config())
        self.addCleanup(host.close)
        name = "acme-api-abc-1-claude-pc"
        self.assertEqual(host.dispatch(project="acme-api", key="ABC-1", brief="Do it", tool="claude", by="orch",
                                       name=name, reuse=False), {"name": name})
        [worker] = host.state()["workers"]
        self.assertEqual((worker["host"], worker["name"], worker["orchestrator"]), ("pc", name, "orch"))
        self.assertEqual(host.transcript(worker=name)["events"][0]["text"], "Do it")
        end = time.monotonic() + 10
        while not computer.rows("SELECT pid FROM runs")[0]["pid"] and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(host.stop(worker=name, by="orch")["state"], "stopped")
        with self.assertRaisesRegex(HubError, "already on pc.*--reuse"):
            while True:  # refused as still stopping until its process ends
                try:
                    host.dispatch(project="acme-api", key="ABC-1", brief="Again", tool="claude", by="orch", name=name,
                                  reuse=False)
                except HubError as exc:
                    if "still stopping" not in str(exc) or time.monotonic() > end:
                        raise
                    time.sleep(0.1)

    def broken_off(self, method: str, params: dict, computer: Computer) -> dict:
        """Asks an agent that dies in the middle of its launch, then a new one with the same number."""
        hook = computer.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\np=$PPID\n"
                        "while [ $p -gt 1 ]; do case $(ps -o args= -p $p) in *asf-console.py*) kill -9 $p; exit;; esac\n"
                        "p=$(ps -o ppid= -p $p | tr -d ' '); done\n")
        hook.chmod(0o755)
        host = RemoteHost(computer.config(), sleep=lambda s: hook.unlink(missing_ok=True) or time.sleep(0.1))
        self.addCleanup(host.close)
        return host.call(method, **params)

    def test_a_launch_that_died_midway_is_done_again(self):
        computer = self.computer()
        name = "acme-api-abc-1-claude-pc"
        got = self.broken_off("dispatch", {"project": "acme-api", "key": "ABC-1", "brief": "Do it", "tool": "claude",
                                           "by": "orch", "name": name, "reuse": False}, computer)
        self.assertEqual(got, {"name": name})
        end = time.monotonic() + 10
        while not computer.rows("SELECT pid FROM runs")[-1]["pid"] and time.monotonic() < end:
            time.sleep(0.05)
        [run] = computer.rows("SELECT state, cwd FROM runs")
        self.assertEqual(run["state"], "running")
        self.assertTrue((Path(run["cwd"]) / "a.txt").is_file())

    def test_a_computer_without_the_plugin_says_so(self):
        computer = self.computer()
        host = RemoteHost(HostConfig("pc", ssh=computer.config().ssh))
        with self.assertRaisesRegex(Disconnected, "not installed"):
            host.state()

    def test_the_plugin_of_the_marketplace_checkout_is_found(self):
        computer = self.computer()
        plugins = computer.home / ".claude" / "plugins" / "marketplaces" / "agentic-sdd-flow"
        plugins.mkdir(parents=True)
        (plugins / "plugins").symlink_to(Path(_paths.REPO_ROOT) / "plugins")
        host = RemoteHost(HostConfig("pc", ssh=computer.config().ssh))
        self.addCleanup(host.close)
        self.assertEqual(host.state()["workers"], [])


if __name__ == "__main__":
    unittest.main()
