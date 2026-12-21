"""Session hub CLI: join, post, read, status, who, sessions, claim, release, locks and feed, plus exit codes."""
from __future__ import annotations

import functools
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, store

SUBCOMMANDS = ("join", "status", "post", "read", "who", "sessions", "claim", "release", "locks", "feed")


class CliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class CommandsTest(CliTestCase):
    def test_join_post_read_with_personal_count_first(self):
        self.assertEqual(self.run_cli("join", "--as", "a-claude", "--tool", "claude", "--project", "acme")[0], 0)
        self.run_cli("post", "--as", "b-codex", "--to", "a-claude", "--kind", "request", "--ref", "ABC-1", "take a look")
        code, out, _ = self.run_cli("read", "--as", "a-claude")
        self.assertEqual(code, 0)
        self.assertTrue(out.splitlines()[0].startswith("Personal unread: 1"), out)
        self.assertIn("take a look", out)
        code, out, _ = self.run_cli("read", "--as", "a-claude", "--json")
        self.assertEqual(json.loads(out)["personal_unread"], 0)
        code, out, _ = self.run_cli("read", "--as", "a-claude")
        self.assertIn("no new messages", out)

    def test_feed_who_sessions_locks_and_status_json(self):
        self.run_cli("join", "--as", "a-claude", "--tool", "claude", "--task", "ABC-1")
        self.run_cli("claim", "ticket:ABC-1", "--as", "a-claude", "--ttl", "30m", "--note", "build")
        self.run_cli("status", "--as", "a-claude", "--state", "working", "--text", "building")
        code, out, _ = self.run_cli("feed", "--json")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data["locks"][0]["key"], "ticket:ABC-1")
        self.assertEqual(data["online"][0]["name"], "a-claude")
        self.assertEqual(json.loads(self.run_cli("--json")[1]), data)
        code, out, _ = self.run_cli("status", "a-claude", "--json")
        self.assertEqual(json.loads(out)[0]["status"], "building")
        code, out, _ = self.run_cli("who")
        self.assertIn("a-claude", out)
        self.assertIn("working", out)
        code, out, _ = self.run_cli("sessions", "a-claude", "--json")
        self.assertEqual([s["task"] for s in json.loads(out)], ["ABC-1"])
        code, out, _ = self.run_cli("locks")
        self.assertIn("ticket:ABC-1", out)
        code, out, _ = self.run_cli("feed")
        self.assertIn("Online (< 15 min): 1", out)
        self.assertIn("Locks: 1", out)

    def test_post_prints_the_message_line(self):
        code, out, _ = self.run_cli("post", "--as", "a-claude", "--kind", "done", "--project", "acme", "all", "green")
        self.assertEqual(code, 0)
        self.assertIn("a-claude -> all [acme] done: all green", out)

    def test_busy_claim_and_foreign_release_fail_with_stderr(self):
        self.run_cli("claim", "ticket:ABC-1", "--as", "a-claude")
        code, out, err = self.run_cli("claim", "ticket:ABC-1", "--as", "b-codex")
        self.assertEqual(code, 3)
        self.assertIn("a-claude", err)
        self.assertEqual(out, "")
        code, _, err = self.run_cli("release", "ticket:ABC-1", "--as", "b-codex")
        self.assertEqual(code, 3)
        code, out, _ = self.run_cli("release", "ticket:ABC-1", "--as", "b-codex", "--force")
        self.assertEqual(code, 0)
        self.assertIn("released: ticket:ABC-1 (held by a-claude)", out)

    def test_cli_busy_lock_exits_3(self):
        self.assertEqual(self.run_cli("claim", "deploy:dev", "--as", "a-claude")[0], 0)
        code, _, err = self.run_cli("claim", "deploy:dev", "--as", "b-codex")
        self.assertEqual(code, 3)
        self.assertTrue(err.startswith("error: "), err)

    def test_bad_tool_is_error(self):
        code, _, err = self.run_cli("join", "--as", "a-x", "--tool", "cursor")
        self.assertEqual(code, 1)
        self.assertIn("tool", err)

    def test_missing_as_is_error(self):
        code, _, err = self.run_cli("post", "hello")
        self.assertEqual(code, 1)
        self.assertIn("--as", err)

    def test_status_positional_name_reads_that_session_without_writing(self):
        self.run_cli("join", "--as", "a-claude", "--tool", "claude")
        self.run_cli("join", "--as", "b-codex", "--tool", "codex")
        code, out, _ = self.run_cli("status", "--as", "a-claude", "b-codex", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([s["name"] for s in json.loads(out)], ["b-codex"])
        code, out, _ = self.run_cli("status", "a-claude", "--json")
        self.assertEqual([(s["state"], s["status"]) for s in json.loads(out)], [("idle", "")])

    def test_status_writes_only_with_state_or_text(self):
        code, _, _ = self.run_cli("status", "--as", "a-claude", "--text", "building the app")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("status", "--as", "a-claude", "--state", "blocked")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("status", "a-claude", "--json")
        self.assertEqual([(s["state"], s["status"]) for s in json.loads(out)], [("blocked", "building the app")])
        code, _, err = self.run_cli("status", "--state", "working")
        self.assertEqual(code, 1)
        self.assertIn("--as", err)

    def test_ttl_overflow_is_a_clear_error(self):
        code, out, err = self.run_cli("claim", "ticket:1", "--as", "a-claude", "--ttl", "99999999999999999999d")
        self.assertEqual(code, 1)
        self.assertIn("ttl", err)
        self.assertNotIn("Traceback", err + out)

    def test_unwritable_hub_dir_is_a_clear_error(self):
        blocker = self.dir / "file"
        blocker.write_text("x", encoding="utf-8")
        with patch.dict(os.environ, {"ASF_HUB_DIR": str(blocker / "hub")}):
            code, out, err = self.run_cli("who")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("error: "), err)
        self.assertNotIn("Traceback", err + out)

    def test_garbage_database_file_is_a_clear_error(self):
        store.db_path().write_bytes(b"this is not a sqlite database" * 100)
        code, out, err = self.run_cli("who")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("error: "), err)
        self.assertNotIn("Traceback", err + out)

    def test_locked_database_is_a_clear_error(self):
        store.Hub().close()
        other = sqlite3.connect(str(store.db_path()), isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        self.addCleanup(other.execute, "ROLLBACK")
        with patch.object(cli, "Hub", functools.partial(store.Hub, busy_timeout=0.1)):
            code, out, err = self.run_cli("post", "--as", "a-claude", "hello")
        self.assertEqual(code, 1)
        self.assertIn("database is busy", err)
        self.assertNotIn("Traceback", err + out)


class ParserTest(unittest.TestCase):
    def test_build_parser_has_every_subcommand(self):
        parser = cli.build_parser()
        extra = {"join": ["--tool", "claude"], "post": ["x"], "claim": ["ticket:1"], "release": ["ticket:1"]}
        handlers = {name: parser.parse_args([name, *extra.get(name, [])]).handler for name in SUBCOMMANDS}
        self.assertTrue(all(callable(h) for h in handlers.values()))
        self.assertEqual(len(set(handlers.values())), len(SUBCOMMANDS))

    def test_bin_wrapper_is_executable_and_lists_subcommands(self):
        wrapper = Path(_paths.CORE_BIN) / "asf-hub"
        self.assertTrue(os.access(wrapper, os.X_OK))
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run([str(wrapper), "--help"], capture_output=True, text=True, timeout=30, check=False,
                                 env={**os.environ, "ASF_HUB_DIR": tmp})
        self.assertEqual(res.returncode, 0, res.stderr)
        for name in SUBCOMMANDS:
            self.assertIn(name, res.stdout)


if __name__ == "__main__":
    unittest.main()


class DeliveryCliTest(CliTestCase):
    def test_cli_post_mode_and_receipt(self):
        code, out, _ = self.run_cli("post", "--as", "o-claude", "--to", "w-claude", "--kind", "request",
                                    "--mode", "steer", "--json", "go")
        self.assertEqual(code, 0)
        m = json.loads(out)
        self.assertEqual(m["mode"], "steer")
        self.assertIn(f"nobody has read #{m['id']}", self.run_cli("receipt", str(m["id"]))[1])
        self.run_cli("read", "--as", "w-claude")
        self.assertRegex(self.run_cli("receipt", str(m["id"]))[1], r"w-claude read it at \d{4}-\d\d-\d\d \d\d:\d\d")

    def test_cli_interrupt_needs_a_human_sender(self):
        code, _, err = self.run_cli("post", "--as", "o-claude", "--to", "w-claude", "--mode", "interrupt", "stop")
        self.assertNotEqual(code, 0)
        self.assertIn("only a human session", err)
