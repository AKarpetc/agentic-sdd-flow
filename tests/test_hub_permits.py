"""Worker permission requests in the hub: asked once, decided once, gone with the worker."""
from __future__ import annotations

import io
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import brief, cli, mcp, orchestrator, permits, store
from asf_hub.store import Hub, HubError

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
WORKER, ORCH = "acme-abc-1-antigravity", "orchestrator-acme"


class Clock:
    def __init__(self):
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


def add_run(h: Hub, name: str = WORKER, project: str = "acme") -> dict:
    cur = h.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, key, cwd, argv, started_at) "
                       "VALUES (?, 'antigravity', ?, ?, 'ABC-1', 'ticket:ABC-1', '/w', '[]', ?)",
                       (name, ORCH, project, T0.isoformat()))
    h.db.execute("UPDATE runs SET state = 'running', pid = ? WHERE id = ?", (os.getpid(), cur.lastrowid))
    h.join(name, "antigravity", project=project)
    h.set_status(name, "working", "editing")
    return dict(h.db.execute("SELECT * FROM runs WHERE id = ?", (cur.lastrowid,)).fetchone())


class PermitsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.clock = Clock()
        self.hub = Hub(self.tmp / "hub.db", clock=self.clock)
        self.addCleanup(self.hub.close)
        self.wrun = add_run(self.hub)

    def test_a_decision_keeps_the_worker_blocked_on_its_next_open_request(self):
        first = permits.ask(self.hub, self.wrun, "git push origin HEAD")
        second = permits.ask(self.hub, self.wrun, "glab mr create")
        permits.decide(self.hub, first["id"], True, "owner")
        w = self.hub.session(WORKER)
        self.assertEqual((w["state"], w["status"]), ("blocked", f"permission #{second['id']}: glab mr create"))
        permits.decide(self.hub, second["id"], True, "owner")
        self.assertEqual(self.hub.session(WORKER)["state"], "working")

    def test_a_request_left_by_an_earlier_run_does_not_keep_the_worker_blocked(self):
        permits.ask(self.hub, dict(self.wrun, id=self.wrun["id"] + 100), "git push from the old run")
        current = permits.ask(self.hub, self.wrun, "glab mr create")
        permits.decide(self.hub, current["id"], True, "owner")
        self.assertEqual(self.hub.session(WORKER)["state"], "working")

    def test_ask_marks_worker_blocked_and_questions_the_orchestrator(self):
        p = permits.ask(self.hub, self.wrun, "git push origin HEAD", reason="push needs the owner")
        self.assertEqual(p["state"], "pending")
        w = self.hub.session(WORKER)
        self.assertEqual((w["state"], w["status"]), ("blocked", f"permission #{p['id']}: git push origin HEAD"))
        [q] = self.hub.read_personal(ORCH, ("question",))
        self.assertEqual((q["sender"], q["ref"]), (WORKER, f"perm:{p['id']}"))
        self.assertIn(f"#{p['id']} {WORKER} asks: git push origin HEAD (push needs the owner)", q["text"])
        self.assertIn(f"asf-hub permit {p['id']} allow|deny", q["text"])

    def test_decide_allows_once_and_returns_worker_to_working(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        got = permits.decide(self.hub, p["id"], True, "owner")
        self.assertEqual((got["state"], got["decided_by"]), ("allowed", "owner"))
        self.assertEqual(self.hub.session(WORKER)["state"], "working")
        event = self.hub.read_personal(ORCH, ("event",))[-1]
        self.assertIn(f"#{p['id']} allowed by owner", event["text"])

    def test_deny_is_recorded_as_denied(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        self.assertEqual(permits.decide(self.hub, p["id"], False, ORCH)["state"], "denied")

    def test_second_decision_is_refused_with_who_and_when(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        permits.decide(self.hub, p["id"], False, "owner")
        with self.assertRaisesRegex(HubError, rf"#{p['id']} already denied by owner at"):
            permits.decide(self.hub, p["id"], True, ORCH)
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "denied")

    def test_close_turns_pending_into_gone_and_decide_then_fails(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        permits.close(self.hub, p["id"], "worker exited")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "gone")
        with self.assertRaisesRegex(HubError, "already gone"):
            permits.decide(self.hub, p["id"], True, "owner")

    def test_close_leaves_a_decided_request_alone(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        permits.decide(self.hub, p["id"], True, "owner")
        permits.close(self.hub, p["id"], "worker exited")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "allowed")

    def test_pending_filters_by_project(self):
        other = add_run(self.hub, "web-abc-2-antigravity", project="web")
        mine = permits.ask(self.hub, self.wrun, "git push")
        permits.ask(self.hub, other, "helm upgrade")
        decided = permits.ask(self.hub, self.wrun, "git merge")
        permits.decide(self.hub, decided["id"], True, "owner")
        self.assertEqual([p["id"] for p in permits.pending(self.hub, ["acme"])], [mine["id"]])
        self.assertEqual(len(permits.pending(self.hub)), 2)

    def test_unknown_id_names_it(self):
        with self.assertRaisesRegex(HubError, "no permission request #42"):
            permits.decide(self.hub, 42, True, "owner")

    def test_credentials_in_a_url_are_masked(self):
        p = permits.ask(self.hub, self.wrun, "git push https://deploy:s3cr3t@git.example.com/acme/api.git")
        self.assertNotIn("s3cr3t", p["title"])
        self.assertIn("https://***@git.example.com", p["title"])

    def test_title_is_cut_to_200_and_masks_secrets(self):
        p = permits.ask(self.hub, self.wrun, "curl -H 'Authorization: Bearer abc' " + "x" * 300)
        self.assertLessEqual(len(p["title"]), 200)
        self.assertNotIn("Bearer abc", p["title"])
        self.assertIn("***", p["title"])


class AnswerSurfacesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        self.perm = permits.ask(self.hub, add_run(self.hub), "git push origin HEAD", reason="push needs the owner")

    def cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_cli_lists_pending_and_permit_allows(self):
        code, out = self.cli("permits")
        self.assertEqual(code, 0)
        self.assertIn(f"#{self.perm['id']} {WORKER} asks: git push origin HEAD (push needs the owner)", out)
        code, out = self.cli("permit", str(self.perm["id"]), "allow", "--as", ORCH)
        self.assertEqual(code, 0)
        self.assertIn(f"#{self.perm['id']} allowed", out)
        got = permits.get(self.hub, self.perm["id"])
        self.assertEqual((got["state"], got["decided_by"]), ("allowed", ORCH))
        self.assertIn("no open permission requests", self.cli("permits")[1])

    def test_cli_permit_needs_a_name_and_a_decision(self):
        with redirect_stdout(io.StringIO()):
            self.assertNotEqual(cli.main(["permit", str(self.perm["id"]), "allow"]), 0)
        with self.assertRaises(SystemExit):
            cli.main(["permit", str(self.perm["id"]), "maybe", "--as", ORCH])

    def test_mcp_hub_permit_decides_as_caller(self):
        srv = mcp.Server(ORCH)
        self.addCleanup(srv.close)
        self.assertIn("hub_permit", {t["name"] for t in mcp.TOOLS})
        out = srv.call_tool("hub_permit", {"id": self.perm["id"], "decision": "deny"})
        self.assertIn("denied", out)
        self.assertEqual(permits.get(self.hub, self.perm["id"])["decided_by"], ORCH)

    def test_brief_puts_permission_requests_first(self):
        self.hub.join("other", "claude", project="acme")
        self.hub.set_status("other", "waiting", "a question")
        text = brief.lines(brief.collect(self.hub))
        needs = text.index("Needs you:")
        self.assertIn(f"#{self.perm['id']} {WORKER} asks: git push origin HEAD", text[needs + 1])

    def test_role_says_permit_only_on_owner_word(self):
        self.assertIn("hub_permit", orchestrator.ROLE)
        self.assertIn("only with the owner's", orchestrator.ROLE)


class MigrationTest(unittest.TestCase):
    def test_old_database_migrates_to_the_new_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hub.db"
            db = sqlite3.connect(path)
            db.execute(store.META)
            for statement in store._statements(store.MIGRATIONS[0]):
                db.execute(statement)
            db.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '1')")
            db.execute("INSERT INTO runs (name, tool, orchestrator, cwd, argv, started_at) "
                       "VALUES ('w', 'claude', 'o', '/w', '[]', '2026-12-21T10:00:00+00:00')")
            db.commit()
            db.close()
            h = Hub(path, clock=Clock())
            self.addCleanup(h.close)
            row = h.db.execute("SELECT name, usage FROM runs").fetchone()
            self.assertEqual((row["name"], row["usage"]), ("w", None))
            self.assertEqual(h.db.execute("SELECT COUNT(*) FROM permissions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
