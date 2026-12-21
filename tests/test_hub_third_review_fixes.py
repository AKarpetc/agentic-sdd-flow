"""Third review round: the hub folder by any spelling, ACP deadlines a queue or a permission cannot outlast, joined
options and api pipelines in the gate, a staged .env left for the successor, a supervisor handoff, the tail limit,
the scope of an archived text, a joined -R, a proposal under another name."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, consolidate, effects, events, gate, mcp, memory, relay
from asf_hub.store import Hub
from test_hub_permits import add_run
from test_memory_review_fixes import Case, runner_for
from test_relay_steps import RelayCase, git


class HubSpellingTest(unittest.TestCase):
    def test_the_hub_folder_named_through_its_variable_asks(self):
        with patch.dict(os.environ, {"ASF_HUB_DIR": "/data/hub", "ASF_MEMORY_DIR": "/data/mem"}):
            protected = [str(p) for p in acp.protected_paths()]
            for line in ('sqlite3 "$ASF_HUB_DIR/hub.db" "update permissions"', "cat ${ASF_MEMORY_DIR}/memory.db"):
                with self.subTest(line=line):
                    out = gate.decision({"toolCall": {"name": "run_command", "args": {"CommandLine": line}}},
                                        gate.merge_ask(None), protected=protected, home="/home/dev")
                    self.assertIsNotNone(out)

    def test_the_default_home_of_the_hub_is_protected_whole(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ".agentic-sdd-flow"
            with patch.dict(os.environ, {"ASF_HUB_DIR": str(home / "hub"), "ASF_MEMORY_DIR": str(home / "memory")}):
                self.assertIn(str(home), [str(p) for p in acp.protected_paths()])


class AcpDeadlineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Hub(Path(tmp.name) / "hub.db")
        self.addCleanup(self.hub.close)
        self.session = acp._Session(self.hub, add_run(self.hub), None, open(os.devnull, "w", encoding="utf-8"),
                                    poll=0.01)
        self.addCleanup(self.session.log.close)
        self.session.send = lambda msg: None

    def test_queued_updates_do_not_outlast_the_deadline(self):
        for _ in range(20000):
            self.session.inbox.put({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {}}})
        with patch.object(self.session, "handle", side_effect=lambda msg: time.sleep(0.001)):
            started = time.monotonic()
            with self.assertRaises(acp.AcpError):
                self.session.call("session/prompt", {}, timeout=0.2)
        self.assertLess(time.monotonic() - started, 2)

    def test_an_unanswered_permission_ends_with_the_turn_deadline(self):
        self.session.inbox.put({"jsonrpc": "2.0", "id": 9, "method": "session/request_permission",
                                "params": {"toolCall": {"title": "git push"}}})
        started = time.monotonic()
        with self.assertRaises(acp.AcpError):
            self.session.call("session/prompt", {}, timeout=0.3)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual([p["state"] for p in acp.permits.decided(self.hub)], ["gone"])


class GateJoinedTest(unittest.TestCase):
    def asks(self, line: str) -> bool:
        return gate.decision({"toolCall": {"name": "run_command", "args": {"CommandLine": line}}},
                             gate.merge_ask(None)) is not None

    def test_joined_short_values_ask(self):
        for line in ("gh -Racme/api pr create", "glab -Racme/api mr note 1 -m x", "git -Csub/dir push",
                     "git -cuser.name=x push", "gh -R acme/api api -X POST repos/acme/api/issues",
                     "gh api repos/acme/x/issues --field=title=x", "gh api repos/acme/x --input=body.json"):
            with self.subTest(line=line):
                self.assertTrue(self.asks(line))

    def test_a_read_piped_into_a_flag_does_not_ask(self):
        for line in ("gh api repos/acme/x/pulls | grep -F foo", "gh api repos/acme/x/pulls && rm -f out.json"):
            with self.subTest(line=line):
                self.assertFalse(self.asks(line))


class StagedEnvLeftTest(RelayCase):
    def test_a_staged_env_file_is_unstaged_for_the_successor(self):
        link = relay.begin(self.hub, self.wrun)
        (self.repo / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        (self.repo / "work.txt").write_text("w\n", encoding="utf-8")
        git(self.repo, "add", ".env", "work.txt")
        relay.wip_commit(link)
        self.assertEqual(git(self.repo, "diff", "--cached", "--name-only"), "")
        self.assertIn("?? .env", git(self.repo, "status", "--porcelain"))


class FallbackProgressTest(RelayCase):
    def test_a_handoff_the_supervisor_wrote_is_no_progress(self):
        previous = self.brief.parent / "handoff-1.md"
        previous.write_text("## Done\n- export\n", encoding="utf-8")
        link = relay.begin(self.hub, self.wrun)
        log = self.tmp / "run.log"
        log.write_text("tail\n", encoding="utf-8")
        relay.fallback_handoff(self.hub, link, log)
        self.assertFalse(relay.progressed(link, previous))


class TailLimitTest(unittest.TestCase):
    def test_the_reread_never_passes_the_limit_and_a_zero_tail_ends(self):
        seen: list[int] = []

        def fake(path, tail_bytes):
            seen.append(tail_bytes)
            return {"used": 0, "size": None, "model": ""}

        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "run.log"
            with open(log, "wb") as out:
                out.truncate(200_000_000)
            with patch.object(events, "_context", side_effect=fake):
                events.context(log)
                events.context(log, tail_bytes=0)
        self.assertLessEqual(max(seen), events.CONTEXT_TAIL_MAX)
        self.assertEqual(seen[-1], 0)


class ArchivedScopeTest(Case):
    def test_an_update_of_a_user_wide_record_checks_archives_of_the_user_scope(self):
        user = memory.Scope("", "")
        rid = self.record("Tests need Docker", user)
        gone = self.record("Tests need Docker and Compose", user)
        self.mem.forget(gone, "stale", "owner", owner=True)
        cid = self.propose("Tests need Docker and Compose")
        ops = [{"candidate": cid, "op": "UPDATE", "target": rid, "text": "Tests need Docker and Compose",
                "reason": "more precise"}]
        consolidate.run(self.mem, runner=runner_for(ops))
        self.assertEqual(self.mem.get(rid)["status"], "active")


class JoinedRepoTest(unittest.TestCase):
    def test_a_joined_repo_option_names_the_mr(self):
        out = effects._command("glab -Racme/api mr create -s f/x", "/tmp")
        self.assertEqual((out or {}).get("key"), "mr-create:acme/api:f/x")


class ProposalNameTest(unittest.TestCase):
    def test_a_proposal_carries_the_session_the_server_belongs_to(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {"ASF_HUB_DIR": f"{tmp}/hub", "ASF_MEMORY_DIR": f"{tmp}/mem"}):
            srv = mcp.Server("w1-claude")
            self.addCleanup(srv.close)
            reply = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "memory_propose", "arguments": {"name": "owner", "text": "Tests need Docker",
                                                        "kind": "semantic"}}})
            self.assertTrue(reply["result"].get("isError"))


if __name__ == "__main__":
    unittest.main()
