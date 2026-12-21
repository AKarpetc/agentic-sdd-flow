"""Memory and effect review findings: a half-built trigram index, an UPDATE that narrows a user-wide record, a forget
racing another writer, a repo option before the subcommand, an MCP call that answered with an error."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import _paths
from asf_hub import consolidate, effects, memory
from test_memory_review_fixes import SHOP, T0, Case, runner_for

CLAUDE_HOOK = Path(_paths.CORE_SCRIPTS) / "hub-effects.py"
USER = memory.Scope("", "")


class TrigramRebuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "memory.db"

    def open(self, trigram: bool) -> memory.Memory:
        with patch.object(memory, "trigram_supported", lambda: trigram):
            mem = memory.Memory(self.path, clock=lambda: T0)
        self.addCleanup(mem.close)
        return mem

    def test_a_failed_rebuild_leaves_no_triggers_so_the_next_open_indexes_the_old_records(self):
        old = self.open(trigram=False)
        with old.tx():
            old.insert_record("Stands are raised through deploy-review-stand", "semantic", SHOP, "agent:w0", 0.7)
        old.close()
        with patch.object(memory, "REBUILD_TRIGRAM", "SELECT no_such_function();"), \
                self.assertRaises(sqlite3.OperationalError):
            self.open(trigram=True)
        again = self.open(trigram=True)
        found = again.db.execute("SELECT rowid FROM records_tri WHERE records_tri MATCH 'eview'").fetchall()
        self.assertEqual(len(found), 1)


class UpdateKeepsTargetScopeTest(Case):
    def test_an_update_of_a_user_wide_record_stays_user_wide(self):
        target = self.record("Tests need Docker", USER)
        cid = self.propose("Tests need Docker 25 or newer")
        out = consolidate.run(self.mem, runner=runner_for([{"candidate": cid, "op": "UPDATE", "target": target,
                                                            "text": "Tests need Docker 25 or newer", "reason": "x"}]))
        self.assertEqual(out["applied"], 1)
        new = self.mem.get(self.mem.get(target)["superseded_by"])
        self.assertEqual((new["repo"], new["repo_id"]), ("", ""))
        self.assertEqual([r["id"] for r in self.mem.records(USER)], [new["id"]])


class ForgetRaceTest(Case):
    def test_forget_reads_the_record_under_its_own_lock(self):
        rid = self.record("Tests need Docker")
        other = sqlite3.connect(str(self.dir / "memory.db"), isolation_level=None)
        self.addCleanup(other.close)
        real_tx = self.mem.tx

        @contextmanager
        def tx_after_another_writer():
            other.execute("UPDATE records SET status = 'archived' WHERE id = ?", (rid,))
            with real_tx() as db:
                yield db

        self.mem.tx = tx_after_another_writer  # type: ignore[method-assign]  — the other writer lands first
        with self.assertRaises(memory.MemoryStoreError):
            self.mem.forget(rid, "obsolete", "w1")
        self.assertEqual([o["op"] for o in self.mem.ops()], [])


class RepoOptionFirstTest(unittest.TestCase):
    def test_a_repo_option_before_the_subcommand_still_names_an_mr(self):
        for command in ("glab -R acme/api mr create -s f/x", "gh --repo acme/api pr create --head f/x",
                        "gh --repo=acme/api pr create -H f/x"):
            with self.subTest(command=command):
                got = effects.classify("Bash", {"command": command}, "/w")
                self.assertEqual(got and got["key"], "mr-create:acme/api:f/x")

    def test_a_repo_option_before_the_subcommand_still_names_a_comment(self):
        for command in ("gh -R acme/api pr comment 5 --body ok", "glab --repo acme/api mr note 12 -m LGTM"):
            with self.subTest(command=command):
                got = effects.classify("Bash", {"command": command}, "/w")
                self.assertEqual(got and got["kind"], "call")


class McpErrorResponseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub_dir = Path(tmp.name) / "hub"

    def claude(self, payload: dict) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "ASF_HUB_SESSION"}
        env.update(ASF_HUB_DIR=str(self.hub_dir), ASF_HUB_SESSION="w1")
        return subprocess.run([sys.executable, str(CLAUDE_HOOK)], input=json.dumps(payload), capture_output=True,
                              text=True, env=env, timeout=30)

    def test_an_mcp_call_that_answered_with_an_error_may_be_retried(self):
        call = {"tool_name": "mcp__gl__create_note", "cwd": "/w", "tool_use_id": "toolu_1",
                "tool_input": {"iid": 1, "body": "hi"}}
        self.claude({**call, "hook_event_name": "PreToolUse"})
        self.claude({**call, "hook_event_name": "PostToolUse",
                     "tool_response": {"isError": True, "content": [{"type": "text", "text": "403 Forbidden"}]}})
        out = self.claude({**call, "hook_event_name": "PreToolUse"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
