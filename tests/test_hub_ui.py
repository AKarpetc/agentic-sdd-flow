"""Session hub page: rendering, the feed API, token and Host checks on writes, the localhost bind."""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, notes, ui
from asf_hub.store import Hub

TOKEN = "t0ken-for-tests"


class UiTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(tmp.name) / "hub.db"
        self.hub = Hub(self.path)
        self.addCleanup(self.hub.close)
        self.server = ui.make_server(0, TOKEN, hub_factory=lambda: Hub(self.path))
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def request(self, method: str, path: str, fields: dict | None = None,
                host: str | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        body = None
        if fields is not None:
            body = urlencode(fields)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()


class PageTest(UiTestCase):
    def test_page_escapes_html(self):
        self.hub.join("a-claude", "claude", project="<b>proj</b>", task="<i>task</i>")
        self.hub.set_status("a-claude", "working", "<script>alert(1)</script>")
        self.hub.claim("a-claude", "ticket:<x>", note="<u>note</u>")
        self.hub.post("a-claude", "<img src=x onerror=alert(2)>", project="<b>proj</b>")
        page = ui.render_page(self.hub.snapshot(), [], TOKEN, "<b>proj</b>")
        for raw in ("<script>alert(1)", "<img src=x", "<b>proj</b>", "<i>task</i>", "<u>note</u>", "ticket:<x>"):
            self.assertNotIn(raw, page)
        for escaped in ("&lt;script&gt;alert(1)&lt;/script&gt;", "&lt;img src=x onerror=alert(2)&gt;",
                        "&lt;i&gt;task&lt;/i&gt;", "&lt;u&gt;note&lt;/u&gt;", "ticket:&lt;x&gt;"):
            self.assertIn(escaped, page)

    def test_page_shows_sessions_runs_locks_feed_and_form(self):
        self.hub.join("a-claude", "claude", project="acme")
        self.hub.claim("a-claude", "ticket:ABC-1")
        self.hub.post("a-claude", "taken ABC-1", project="acme")
        run = {"id": 7, "name": "acme-ABC-2-claude", "tool": "claude", "card": "ABC-2", "branch": "feat/abc-2",
               "state": "running", "alive": True, "exit_code": None, "started_at": "2026-12-18T10:00:00+00:00",
               "log": "runs/7.log", "orchestrator": "acme-lead-claude", "project": "acme"}
        page = ui.render_page(self.hub.snapshot(), [run], TOKEN, None)
        for text in ("Sessions", "Runs", "Locks", "Feed", "Message sessions", 'class="online"', "acme-ABC-2-claude",
                     "ticket:ABC-1", "Unlock", "taken ABC-1", "15000"):
            self.assertIn(text, page)

    def test_page_marks_stale_lock(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        self.hub.set_status("a-claude", "done", "merged")
        page = ui.render_page(self.hub.snapshot(), [], TOKEN, None)
        self.assertIn("stale: holder is done", page)

    def test_unlock_of_a_live_lock_asks_first_and_a_stale_one_does_not(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        self.hub.claim("b-claude", "ticket:ABC-2")
        self.hub.set_status("b-claude", "done", "merged")
        page = ui.render_page(self.hub.snapshot(), [], TOKEN, None)
        self.assertIn('<button class=unlock data-key="ticket:ABC-1" data-stale="0">', page)
        self.assertIn('<button class=unlock data-key="ticket:ABC-2" data-stale="1">', page)
        self.assertIn("if(b.dataset.stale!=='1'&&!confirm(", page)

    def test_request_handler_times_out_idle_connections(self):
        self.assertEqual(ui.Handler.timeout, 10)

    def test_page_needs_token(self):
        self.assertEqual(self.request("GET", "/")[0], 403)
        status, body = self.request("GET", f"/?token={TOKEN}")
        self.assertEqual(status, 200)
        self.assertIn("Message sessions", body.decode())


class FeedTest(UiTestCase):
    def test_feed_returns_new_messages_since_id(self):
        first = self.hub.post("a-claude", "one")
        self.hub.post("b-codex", "two", project="acme")
        status, body = self.request("GET", f"/api/feed?since={first['id']}&token={TOKEN}")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual([m["text"] for m in data["messages"]], ["two"])
        self.assertEqual(data["last_id"], first["id"] + 1)
        self.assertEqual(data["runs"], [])
        self.assertEqual(sorted(s["name"] for s in data["sessions"]), ["a-claude", "b-codex"])

    def test_feed_filters_by_project(self):
        self.hub.post("a-claude", "one", project="other")
        self.hub.post("a-claude", "two", project="acme")
        data = json.loads(self.request("GET", f"/api/feed?project=acme&token={TOKEN}")[1])
        self.assertEqual([m["text"] for m in data["messages"]], ["two"])

    def test_feed_requires_token(self):
        self.hub.post("a-claude", "secret")
        self.assertEqual(self.request("GET", "/api/feed?since=0&token=wrong")[0], 403)


class WriteTest(UiTestCase):
    def test_unlock_requires_token(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        status, _ = self.request("POST", "/api/unlock", {"key": "ticket:ABC-1", "token": "wrong"})
        self.assertEqual(status, 403)
        self.assertEqual([lk["key"] for lk in self.hub.locks()], ["ticket:ABC-1"])

    def test_unlock_with_token_frees_lock(self):
        self.hub.claim("a-claude", "ticket:ABC-1")
        status, body = self.request("POST", "/api/unlock", {"key": "ticket:ABC-1", "token": TOKEN})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["released"], "ticket:ABC-1")
        self.assertEqual(self.hub.locks(), [])

    def test_unlock_of_free_key_is_a_clear_error(self):
        status, body = self.request("POST", "/api/unlock", {"key": "ticket:ABC-9", "token": TOKEN})
        self.assertEqual(status, 400)
        self.assertIn("not held", json.loads(body)["error"])

    def test_archive_takes_a_note_off_the_page(self):
        note = notes.add(self.hub, "a-claude", "Handoff", "Next: CSV", project="acme")
        self.assertIn(b"Next: CSV", self.request("GET", f"/?token={TOKEN}&project=acme")[1])
        self.assertNotIn(b"Next: CSV", self.request("GET", f"/?token={TOKEN}&project=blog")[1])
        self.assertEqual(self.request("POST", "/api/archive", {"id": note["id"], "token": "wrong"})[0], 403)
        self.assertEqual(self.request("POST", "/api/archive", {"id": "x", "token": TOKEN})[0], 400)
        self.assertEqual(self.request("POST", "/api/archive", {"id": note["id"], "token": TOKEN})[0], 200)
        self.assertNotIn(b"Next: CSV", self.request("GET", f"/?token={TOKEN}")[1])

    def test_post_from_page_is_from_human(self):
        fields = {"to": "a-claude", "kind": "request", "text": "rebase please", "project": "acme", "token": TOKEN}
        status, _ = self.request("POST", "/api/post", fields)
        self.assertEqual(status, 200)
        m = self.hub.feed()[-1]
        self.assertEqual((m["sender"], m["recipient"], m["kind"], m["text"], m["project"]),
                         ("human", "a-claude", "request", "rebase please", "acme"))
        self.assertEqual(self.hub.session("human")["tool"], "human")

    def test_post_with_foreign_host_is_refused(self):
        fields = {"to": "all", "kind": "update", "text": "hi", "project": "", "token": TOKEN}
        status, _ = self.request("POST", "/api/post", fields, host=f"evil.example:{self.port}")
        self.assertEqual(status, 403)
        self.assertEqual(self.hub.feed(), [])

    def test_post_from_localhost_name_is_accepted(self):
        fields = {"to": "all", "kind": "update", "text": "hi", "project": "", "token": TOKEN}
        status, _ = self.request("POST", "/api/post", fields, host=f"localhost:{self.port}")
        self.assertEqual(status, 200)

    def test_server_binds_localhost_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")


class CommandTest(unittest.TestCase):
    def test_ui_command_defaults_to_port_8765(self):
        args = cli.build_parser().parse_args(["ui"])
        self.assertEqual((args.port, args.project, args.token), (8765, None, None))

    def test_page_url_carries_token_and_project(self):
        self.assertEqual(ui.page_url(8765, "abc", None), "http://127.0.0.1:8765/?token=abc")
        self.assertEqual(ui.page_url(8765, "abc", "my app"), "http://127.0.0.1:8765/?token=abc&project=my+app")


if __name__ == "__main__":
    unittest.main()
