"""asf-console: the commands, the token file and the launchd agent."""
from __future__ import annotations

import io
import json
import os
import plistlib
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths

from asf_console import cli, hosts, launchd, service
from asf_console.fleet import Fleet
from asf_hub.store import HubError


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_CONSOLE_DIR": str(self.dir / "console"), "HOME": tmp.name,
                                      "ASF_HUB_DIR": str(self.dir / "hub"), "PATH": "/opt/tools & more:/usr/bin"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ASF_HUB_WORKER", None)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.addCleanup(setattr, sys, "path", list(sys.path))

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TokenTest(Base):
    def test_the_token_is_made_once_and_only_its_owner_reads_it(self):
        first = cli.token()
        self.assertGreaterEqual(len(first), 32)
        self.assertEqual(cli.token(), first)
        self.assertEqual(stat.S_IMODE((self.dir / "console" / "token").stat().st_mode), 0o600)

    def test_an_empty_token_file_is_an_error_not_an_open_door(self):
        (self.dir / "console").mkdir()
        (self.dir / "console" / "token").write_text("\n")
        code, _, err = self.main("open")
        self.assertEqual(code, 1)
        self.assertIn("token", err)


class CommandTest(Base):
    def test_a_worker_may_not_use_the_console(self):
        with patch.dict(os.environ, {"ASF_HUB_WORKER": "1"}):
            for command in ("run", "install", "uninstall", "open"):
                with self.subTest(command=command):
                    code, _, err = self.main(command)
                    self.assertEqual(code, 1)
                    self.assertIn("worker", err)

    def serve(self, token: str) -> int:
        server = service.make_server(0, token, Fleet("mac", {}), self.dir)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port(server.server_address[1])
        return server.server_address[1]

    def test_open_gives_the_token_after_the_hash(self):
        port = self.serve(cli.token())
        with patch.object(cli.webbrowser, "open", return_value=True) as browser:
            self.assertEqual(self.main("open")[0], 0)
        url = f"http://127.0.0.1:{port}/#token={cli.token()}"
        browser.assert_called_once_with(url)
        self.assertEqual(self.main("open", "--print")[1].strip(), url)

    def test_the_token_is_not_given_to_another_program_on_the_port(self):
        self.serve("another-token")
        with patch.object(cli.webbrowser, "open") as browser:
            code, out, err = self.main("open")
            printed = self.main("open", "--print")
        self.assertEqual((code, printed[0], browser.called), (1, 1, False))
        self.assertIn("not this console", err)
        self.assertNotIn(cli.token(), out + err + printed[1] + printed[2])

    def port(self, number: int) -> None:
        path = hosts.write_default()
        path.write_text(path.read_text().replace("{", f'{{"port": {number},', 1))

    def test_open_without_a_service_says_how_to_start_it(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port(sock.getsockname()[1])
            with patch.object(cli.webbrowser, "open") as browser:
                code, _, err = self.main("open")
            self.assertEqual((code, browser.called), (1, False))
            self.assertIn("asf-console install", err)

    def test_a_busy_port_is_one_line(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.port(sock.getsockname()[1])
            code, _, err = self.main("run")
        self.assertEqual((code, err.count("\n")), (1, 1))
        self.assertIn(str(sock and hosts.load().port), err)

    def test_a_wrong_hosts_file_is_one_line(self):
        hosts.write_default().write_text("{")
        code, _, err = self.main("run")
        self.assertEqual((code, err.count("\n")), (1, 1))

    def test_run_serves_the_page(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.port(port)
        env = {**os.environ, "PATH": "/usr/bin:/bin"}
        proc = subprocess.Popen([sys.executable, str(Path(_paths.CONSOLE_SCRIPTS) / "asf-console.py"), "run"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        timer = threading.Timer(20, proc.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        try:
            self.assertIn(str(port), proc.stdout.readline())
            with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                conn.sendall(f"GET / HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
                self.assertIn(b"200", conn.recv(100))
        finally:
            proc.terminate()
            proc.communicate(timeout=10)


class FakeFleet:
    """Records what the commands asked of the service."""
    pollers: dict = {}

    def __init__(self):
        self.calls: list[tuple] = []
        self.answer: object = {}

    def __getattr__(self, name: str):
        def call(*args, **kw):
            self.calls.append((name, args, kw))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return call


class WorkerCommandTest(Base):
    def setUp(self):
        super().setUp()
        os.environ.pop("ASF_HUB_SESSION", None)
        self.fleet = FakeFleet()
        server = service.make_server(0, cli.token(), self.fleet, self.dir)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.shutdown)
        path = hosts.write_default()
        path.write_text(path.read_text().replace("{", f'{{"port": {server.server_address[1]},', 1))

    def test_dispatch_sends_the_brief_and_says_where_the_worker_is(self):
        brief = self.dir / "brief.md"
        brief.write_text("Add paging")
        self.fleet.answer = {"host": "pc", "name": "w-pc"}
        code, out, err = self.main("dispatch", "--as", "orch", "--project", "acme", "--key", "A-1", "--brief", str(brief),
                                   "--base", "origin/main")
        self.assertEqual((code, out, err), (0, "launched w-pc on pc\n", ""))
        self.assertEqual(self.fleet.calls, [("dispatch", ("auto", "acme", "A-1", "Add paging", "claude"), {
            "model": None, "by": "orch", "base": "origin/main", "reuse": False})])

    def test_tell_joins_its_words_and_leaves_the_machine_to_the_service(self):
        self.fleet.answer = {"how": "resume"}
        self.assertEqual(self.main("tell", "w-pc", "--as", "orch", "fix", "it")[:2], (0, "w-pc goes on with it\n"))
        self.assertEqual(self.fleet.calls, [("tell", (), {"host": None, "worker": "w-pc", "text": "fix it", "now": False,
                                                          "by": "orch"})])

    def test_a_session_acts_only_under_its_own_name(self):
        with patch.dict(os.environ, {"ASF_HUB_SESSION": "orch"}):
            code, _, err = self.main("stop", "w-pc", "--as", "owner")
        self.assertEqual((code, self.fleet.calls), (1, []))
        self.assertIn("--as orch", err)

    def test_a_refusal_is_one_line_and_a_missing_service_says_how_to_start_it(self):
        self.fleet.answer = HubError("w-pc is not running")
        code, _, err = self.main("stop", "w-pc", "--as", "orch")
        self.assertEqual((code, err), (1, "asf-console: w-pc is not running\n"))
        path = hosts.console_dir() / "hosts.json"
        path.write_text('{"port": 1025, "home": "mac", "hosts": {"mac": {}}}')
        self.assertIn("asf-console install", self.main("team")[2])

    def test_team_names_every_machine_and_worker(self):
        self.fleet.answer = {"hidden": 0, "workers": [{"name": "w-pc", "host": "pc", "card": "A-1", "state": "waiting",
                                                       "text": "Which size?"}],
                             "hosts": [{"name": "mac", "online": True, "live": 1, "slots": 2},
                                       {"name": "pc", "online": False, "since": "14:05", "error": "no route"},
                                       {"name": "pc2", "online": None}]}
        self.assertEqual(self.main("team")[1].splitlines(), [
            "mac: 1 working, room for 2 more", "pc: no connection since 14:05: no route", "pc2: connecting",
            "w-pc (pc) A-1 - waiting: Which size?"])
        self.fleet.answer["workers"][0].update(name="w", home_name="w.pc")
        self.assertIn("w.pc (pc) A-1", self.main("team")[1])


class HostsCheckTest(Base):
    def test_every_machine_answers_with_what_it_lacks(self):
        (self.dir / "console").mkdir()
        (self.dir / "console" / "hosts.json").write_text(json.dumps({"home": "mac", "hosts": {
            "mac": {"projects": {"acme": str(self.dir / "nowhere")}, "tools": ["claude"]},
            "pc": {"ssh": ["false"], "projects": {}}}}))
        code, out, _ = self.main("hosts", "check", "--json")
        found = json.loads(out)
        self.assertEqual((code, set(found)), (1, {"mac", "pc"}))
        self.assertIn("not a git repository", " ".join(found["mac"]))
        self.assertIn("connection to pc ended", found["pc"][0])


class LaunchdTest(Base):
    def setUp(self):
        super().setUp()
        self.calls: list[list[str]] = []
        self.failures = 0
        for target, value in ((launchd, "_run"),):
            patcher = patch.object(target, value, self.launchctl)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("platform", "darwin"),):
            patcher = patch.object(launchd.sys, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        sleep = patch.object(launchd.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.plist = self.dir / "Library" / "LaunchAgents" / "com.agentic-sdd-flow.console.plist"

    def launchctl(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        if argv[1] == "bootstrap" and self.failures:
            self.failures -= 1
            return 5, "Input/output error"
        return 0, ""

    def test_install_starts_the_service_with_the_path_it_was_called_with(self):
        code, out, err = self.main("install")
        self.assertEqual((code, err), (0, ""))
        plist = plistlib.loads(self.plist.read_bytes())
        self.assertEqual((plist["Label"], plist["KeepAlive"]), ("com.agentic-sdd-flow.console", True))
        self.assertEqual(plist["EnvironmentVariables"]["PATH"], "/opt/tools & more:/usr/bin")
        self.assertEqual(plist["EnvironmentVariables"]["ASF_HUB_DIR"], str(self.dir / "hub"))
        self.assertEqual(plist["ProgramArguments"][-2:],
                         [str(Path(_paths.CONSOLE_SCRIPTS) / "asf-console.py"), "run"])
        self.assertEqual([c[1] for c in self.calls], ["bootout", "bootstrap"])
        self.assertIn("hosts.json", out)
        self.assertNotIn(cli.token(), out + self.plist.read_text())

    def test_the_marketplace_checkout_wins_over_the_versioned_copy(self):
        market = self.dir / ".claude" / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "asf-console"
        market.mkdir(parents=True)
        self.main("install")
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["ProgramArguments"][-2],
                         str(market / "scripts" / "asf-console.py"))

    def test_the_marketplace_is_looked_for_in_the_configured_claude_folder(self):
        market = self.dir / "cc" / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "asf-console"
        market.mkdir(parents=True)
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.dir / "cc")}):
            self.main("install")
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["ProgramArguments"][-2],
                         str(market / "scripts" / "asf-console.py"))

    def test_install_again_keeps_the_hosts_and_waits_for_the_old_service_to_go(self):
        path = hosts.write_default()
        mine = path.read_text().replace("{}", '{"acme": "/src/acme"}')
        path.write_text(mine)
        self.failures = 2
        self.assertEqual(self.main("install")[0], 0)
        self.assertEqual(path.read_text(), mine)
        self.assertEqual([c[1] for c in self.calls].count("bootstrap"), 3)

    def test_a_service_that_does_not_start_is_an_error(self):
        self.failures = 1000
        code, _, err = self.main("install")
        self.assertEqual(code, 1)
        self.assertIn("Input/output error", err)

    def test_uninstall_stops_the_service_and_keeps_the_settings(self):
        self.main("install")
        self.assertEqual(self.main("uninstall")[0], 0)
        self.assertFalse(self.plist.exists())
        self.assertTrue((self.dir / "console" / "hosts.json").exists())

    def test_elsewhere_than_macos_the_service_is_started_by_hand(self):
        with patch.object(launchd.sys, "platform", "linux"):
            code, _, err = self.main("install")
        self.assertEqual((code, self.calls), (1, []))
        self.assertIn("asf-console run", err)


if __name__ == "__main__":
    unittest.main()
