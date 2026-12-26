"""asf-console: the poller's memory and the HTTP routes with their checks."""
from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from asf_console import service
from asf_console.fleet import Fleet
from asf_console.poller import Poller
from asf_hub.resources import NoRoom
from asf_hub.store import HubError

TOKEN = "t0ken-for-tests"


class FakeHost:
    """Records the calls and answers what the test set."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.error: Exception | None = None
        self.polls = 0
        self.rows: list[dict] | None = None

    def state(self, all_finished: bool = False) -> dict:
        self.polls += 1
        if self.error:
            raise self.error
        if self.rows is not None:
            shown = [row for row in self.rows if all_finished or not row["old"]]
            return {"host": {"name": "mac"}, "workers": shown, "hidden": len(self.rows) - len(shown)}
        return {"host": {"name": "mac", "live": self.polls}, "workers": [{"name": "w1", "old": False, "all": all_finished}],
                "hidden": 0 if all_finished else 2}

    def __getattr__(self, name: str):
        def call(*args, **kw):
            if self.error:
                raise self.error
            self.calls.append((name, args, kw))
            return {"did": name}
        return call


def wait_for(check, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError("condition not met in time")
        time.sleep(0.005)


class PollerTest(unittest.TestCase):
    def poller(self, **kw) -> tuple[FakeHost, Poller]:
        host = FakeHost()
        poller = Poller("mac", host, **{"interval": 0.01, "idle": 60, **kw})
        self.addCleanup(poller.close)
        return host, poller

    def test_the_first_question_gets_a_state_and_polling_goes_on(self):
        host, poller = self.poller()
        self.assertEqual(host.polls, 0)
        state = poller.state()
        self.assertEqual((state["host"]["online"], state["workers"][0]["name"]), (True, "w1"))
        wait_for(lambda: host.polls > 3)

    def test_polling_stops_when_nobody_looks_and_starts_again(self):
        host, poller = self.poller(idle=0.05)
        poller.state()
        time.sleep(0.15)
        stopped = host.polls
        time.sleep(0.1)
        self.assertEqual(host.polls, stopped)
        self.assertEqual(poller.state()["host"]["live"], stopped + 1)

    def test_an_error_keeps_the_last_state_and_says_since_when(self):
        host, poller = self.poller(interval=60)
        poller.state()
        host.error = HubError("database is busy, try again")
        poller.refresh()
        first = poller.state()
        self.assertEqual((first["host"]["online"], first["host"]["error"], first["workers"][0]["name"]),
                         (False, "database is busy, try again", "w1"))
        poller.refresh()
        self.assertEqual(poller.state()["host"]["since"], first["host"]["since"])
        host.error = None
        poller.refresh()
        self.assertEqual((poller.state()["host"]["online"], poller.state()["host"]["since"]), (True, None))

    def test_a_machine_never_reached_has_its_name_and_no_workers(self):
        host, poller = self.poller()
        host.error = OSError("no hub")
        state = poller.state()
        self.assertEqual((state["host"]["name"], state["host"]["online"], state["workers"]), ("mac", False, []))

    def test_all_finished_workers_are_read_as_soon_as_they_are_asked_for(self):
        _, poller = self.poller(interval=60)
        self.assertFalse(poller.state()["workers"][0]["all"])
        self.assertTrue(poller.state(all_finished=True)["workers"][0]["all"])


    def test_hiding_the_older_workers_works_at_once(self):
        host, poller = self.poller(interval=60)
        host.rows = [{"name": "w1", "old": False}, {"name": "w0", "old": True}]
        shown = poller.state(all_finished=True)
        self.assertEqual(([w["name"] for w in shown["workers"]], shown["hidden"]), (["w1", "w0"], 0))
        shown = poller.state()
        self.assertEqual(([w["name"] for w in shown["workers"]], shown["hidden"]), (["w1"], 1))


class ServiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.page = Path(tmp.name)
        for name in ("index.html", "app.mjs", "style.css", "secret.txt"):
            (self.page / name).write_text(name)
        self.host = FakeHost()
        self.poller = Poller("mac", self.host, interval=60)
        self.addCleanup(self.poller.close)
        self.server = service.make_server(0, TOKEN, Fleet("mac", {"mac": self.poller}), self.page)
        self.addCleanup(self.server.server_close)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def ask(self, method: str, path: str, body: object = None, **headers: str) -> tuple[int, object]:
        all_headers = {"Host": f"127.0.0.1:{self.port}", "Authorization": f"Bearer {TOKEN}", **headers}
        if body is not None:
            all_headers.setdefault("Content-Type", "application/json")
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body=data, headers={k: v for k, v in all_headers.items() if v})
        self.response = conn.getresponse()
        raw = self.response.read()
        return self.response.status, (json.loads(raw) if "json" in self.response.headers["Content-Type"] else raw)

    def test_the_page_is_open_and_only_its_files_are_served(self):
        self.assertEqual(self.ask("GET", "/", Authorization=""), (200, b"index.html"))
        self.assertIn("default-src 'none'", self.response.headers["Content-Security-Policy"])
        self.assertEqual(self.ask("GET", "/app.mjs?v=1", Authorization=""), (200, b"app.mjs"))
        for path in ("/secret.txt", "/../test_console_service.py", "/%2e%2e/x", "/page/app.mjs", "/api/nope"):
            with self.subTest(path=path):
                self.assertEqual(self.ask("GET", path)[0], 404)

    def test_the_api_needs_the_token(self):
        for value in ("", "Bearer wrong", "Bearer ", TOKEN, "Bearer tök"):
            with self.subTest(value=value):
                self.assertEqual(self.ask("GET", "/api/state", Authorization=value.encode().decode("latin-1"))[0], 403)
                self.assertEqual(self.ask("POST", "/api/stop", {"host": "mac", "worker": "w"},
                                          Authorization=value.encode().decode("latin-1"))[0], 403)
        self.assertEqual((self.host.polls, self.host.calls), (0, []))

    def test_a_foreign_host_or_origin_is_refused(self):
        for headers in ({"Host": "evil.example"}, {"Host": "evil.example:80"}, {"Origin": "https://evil.example"},
                        {"Origin": "http://127.0.0.1:1"}, {"Origin": "null"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.ask("GET", "/api/state", **headers)[0], 403)
        self.assertEqual(self.ask("GET", "/api/state", Host=f"localhost:{self.port}")[0], 200)
        self.assertEqual(self.ask("GET", "/api/state", Origin=f"http://127.0.0.1:{self.port}")[0], 200)

    def test_the_state_of_the_machines(self):
        status, body = self.ask("GET", "/api/state")
        self.assertEqual((status, [h["name"] for h in body["hosts"]], body["workers"][0]["name"], body["hidden"]),
                         (200, ["mac"], "w1", 2))
        self.assertTrue(self.ask("GET", "/api/state?finished=all")[1]["workers"][0]["all"])

    def test_the_transcript(self):
        self.assertEqual(self.ask("GET", "/api/transcript?host=mac&worker=w1&start=7&version=abc")[0], 200)
        self.assertEqual(self.ask("GET", "/api/transcript?host=mac&worker=w1")[0], 200)
        self.assertEqual(self.host.calls, [("transcript", (), {"worker": "w1", "start": 7, "version": "abc"}),
                                           ("transcript", (), {"worker": "w1", "start": None, "version": None})])
        for query in ("host=nope&worker=w1", "worker=w1"):
            self.assertEqual(self.ask("GET", f"/api/transcript?{query}")[0], 404)
        self.assertEqual(self.ask("GET", "/api/transcript?host=mac&worker=w1&start=x")[0], 400)

    def test_the_notes_need_the_token_and_come_with_what_is_missing(self):
        self.assertEqual(self.ask("GET", "/api/notes", Authorization="")[0], 403)
        self.host.error = HubError("no hub")
        self.assertEqual(self.ask("GET", "/api/notes"), (200, {"notes": [], "missing": ["mac: no hub"]}))

    def test_the_actions_reach_the_machine_and_refresh_its_state(self):
        self.ask("GET", "/api/state")
        self.assertEqual(self.ask("POST", "/api/tell", {"host": "mac", "worker": "w1", "text": "hi", "now": True}),
                         (200, {"did": "tell"}))
        self.assertEqual(self.host.polls, 2)
        self.ask("POST", "/api/stop", {"host": "mac", "worker": "w1"})
        self.ask("POST", "/api/permit", {"host": "mac", "id": 4, "allow": False})
        self.ask("POST", "/api/dispatch", {"host": "mac", "project": "acme", "key": "A-1", "brief": "b",
                                           "tool": "claude"})
        self.assertEqual(self.host.calls, [
            ("tell", ("w1", "hi"), {"now": True, "by": "owner"}), ("stop", ("w1",), {"by": "owner"}),
            ("permit", (4, False), {}),
            ("dispatch", ("acme", "A-1", "b", "claude"), {"model": None, "by": "owner", "base": "HEAD"})])

    def test_a_launch_by_auto_refreshes_the_machine_that_took_it(self):
        with patch.object(self.server.fleet, "dispatch", return_value={"host": "mac", "name": "w2"}):
            self.ask("POST", "/api/dispatch", {"host": "auto", "project": "acme", "key": "A-1", "brief": "b",
                                               "tool": "claude"})
        self.assertEqual(self.host.polls, 1)

    def test_wrong_input_is_refused_by_its_field(self):
        cases = [("/api/tell", {"host": "mac", "worker": "w1"}, "text"),
                 ("/api/tell", {"host": "mac", "worker": "w1", "text": "x", "now": "yes"}, "now"),
                 ("/api/permit", {"host": "mac", "id": "4", "allow": True}, "id"),
                 ("/api/permit", {"host": "mac", "id": True, "allow": True}, "id"),
                 ("/api/stop", ["mac"], "object"), ("/api/stop", b"{", "JSON")]
        for path, body, word in cases:
            with self.subTest(path=path, word=word):
                status, answer = self.ask("POST", path, body)
                self.assertEqual(status, 400)
                self.assertIn(word, answer["error"])
        self.assertEqual(self.ask("POST", "/api/stop", {"host": "nope", "worker": "w"})[0], 404)
        self.assertEqual(self.ask("POST", "/api/nope", {})[0], 404)
        self.assertEqual(self.ask("POST", "/api/stop", b"host=mac", **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.ask("POST", "/api/stop", b"x" * (service.MAX_BODY + 1))[0], 413)
        self.assertEqual(self.host.calls, [])

    def test_half_an_emoji_does_not_break_the_state(self):
        self.host.rows = [{"name": "w1", "old": False, "text": "\ud83d"}]
        self.assertEqual(self.ask("GET", "/api/state")[1]["workers"][0]["text"], "\ud83d")

    def test_an_error_carries_no_secret(self):
        self.host.error = HubError("git: https://bob:hunter2@example.com is gone")
        status, body = self.ask("POST", "/api/stop", {"host": "mac", "worker": "w1"})
        self.assertEqual(status, 400)
        self.assertNotIn("hunter2", body["error"])

    def test_the_service_proves_that_it_has_the_token(self):
        status, body = self.ask("GET", "/api/proof?nonce=abc", Authorization="")
        self.assertEqual((status, body), (200, {"proof": service.proof(TOKEN, "abc")}))
        self.assertNotIn(TOKEN, json.dumps(body))
        self.assertEqual(self.ask("GET", "/api/proof", Authorization="")[0], 400)

    def test_errors_of_the_machine(self):
        for error, status in ((HubError("no runs"), 400), (NoRoom("no room"), 409), (OSError("disk"), 500)):
            with self.subTest(status=status):
                self.host.error = error
                with patch.object(service.sys, "stderr", io.StringIO()) as log:
                    self.assertEqual(self.ask("POST", "/api/stop", {"host": "mac", "worker": "w"}),
                                     (status, {"error": str(error)}))
                self.assertEqual("Traceback" in log.getvalue(), status == 500)


if __name__ == "__main__":
    unittest.main()
