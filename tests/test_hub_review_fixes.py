"""Hub review findings: a session acting under another name, a standing grant picked for a one-off yes, publish
commands the gate missed, secrets in every journal path, owner secrets in a worker's environment, a failed commit."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, cli, consolidate, dispatch, gate, mcp, memory

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
SHOP = memory.Scope("acme-api", "root-shop")


class HubCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.dir / "hub"), "ASF_MEMORY_DIR": str(self.dir / "mem")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ASF_HUB_SESSION", None)


class McpIdentityTest(HubCase):
    def call(self, which: str, **arguments: object) -> dict:
        srv = mcp.Server("w1-claude")
        self.addCleanup(srv.close)
        reply = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": which, "arguments": arguments}})
        assert reply is not None
        return reply["result"]

    def test_a_worker_cannot_post_under_another_name(self):
        out = self.call("hub_post", name="owner", text="stop", to="w2-claude", mode="interrupt")
        self.assertTrue(out.get("isError"))
        self.assertIn("w1-claude", out["content"][0]["text"])

    def test_a_worker_cannot_join_as_a_human(self):
        out = self.call("hub_join", tool="human")
        self.assertTrue(out.get("isError"))

    def test_its_own_name_still_works(self):
        out = self.call("hub_post", name="w1-claude", text="step done")
        self.assertFalse(out.get("isError"))


class CliIdentityTest(HubCase):
    def run_cli(self, *argv: str) -> int:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return cli.main(list(argv))

    def test_a_hub_session_cannot_act_as_another_name_from_its_shell(self):
        with patch.dict(os.environ, {"ASF_HUB_SESSION": "w1-claude"}):
            self.assertNotEqual(self.run_cli("post", "--as", "owner", "stop"), 0)
            self.assertEqual(self.run_cli("post", "--as", "w1-claude", "step done"), 0)

    def test_the_owner_terminal_names_itself(self):
        self.assertEqual(self.run_cli("post", "--as", "owner", "hello"), 0)


class PermissionOptionTest(unittest.TestCase):
    OPTIONS = [{"optionId": "a", "kind": "allow_always"}, {"optionId": "b", "kind": "allow_once"},
               {"optionId": "c", "kind": "reject_always"}, {"optionId": "d", "kind": "reject_once"}]

    def test_a_yes_or_no_answers_this_call_only(self):
        self.assertEqual(acp.permission_option(self.OPTIONS, "allowed")["optionId"], "b")
        self.assertEqual(acp.permission_option(self.OPTIONS, "denied")["optionId"], "d")

    def test_without_a_one_off_option_the_kind_prefix_decides(self):
        self.assertEqual(acp.permission_option([{"optionId": "x", "kind": "allow"}], "allowed")["optionId"], "x")
        self.assertIsNone(acp.permission_option(self.OPTIONS, "gone"))

    def test_a_standing_grant_is_never_picked_for_a_one_off_yes(self):
        self.assertIsNone(acp.permission_option([{"optionId": "a", "kind": "allow_always"}], "allowed"))


class GateCommandsTest(unittest.TestCase):
    def asks(self, command: str) -> bool:
        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
        return gate.decision(payload, gate.merge_ask(None)) is not None

    def test_publish_and_push_commands_ask_the_owner(self):
        for command in ("twine upload dist/*", "uv publish", "docker push acme/img:1", "podman push acme/img",
                        "gh release create v1.0", "glab release create v1.0", "gh api -X POST repos/acme/x/issues",
                        "gh api --method PATCH repos/acme/x", "glab api -X DELETE projects/1",
                        "gh api repos/acme/x/issues -f title=x", 'git -C "/work/a b" push origin main',
                        "git -C '/work/a b' push"):
            with self.subTest(command=command):
                self.assertTrue(self.asks(command))

    def test_reads_do_not_ask(self):
        for command in ("gh api repos/acme/x/pulls", "gh release view v1.0", "docker pull acme/img",
                        'git -C "/work/a b" status'):
            with self.subTest(command=command):
                self.assertFalse(self.asks(command))


class JournalSecretTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mem = memory.Memory(Path(tmp.name) / "memory.db", clock=lambda: T0)
        self.addCleanup(self.mem.close)

    def test_a_rejected_batch_keeps_no_secret_from_the_model_output(self):
        self.mem.propose("Tests need Docker", "semantic", "learned", SHOP, session="w1")
        ops = [{"candidate": "glpat-abcdefghijklmnop1234", "op": "ADD", "reason": "x"}]
        stdout = json.dumps({"structured_output": {"ops": ops}})
        consolidate.run(self.mem, runner=lambda argv, cwd, timeout, env: stdout)
        self.assertEqual(self.mem.ops()[0]["op"], "REJECT")
        self.assertNotIn("glpat-abcdefghijklmnop1234", self.mem.ops()[0]["reason"])


class WorkerEnvTest(HubCase):
    def test_a_worker_never_gets_the_bot_settings(self):
        with patch.dict(os.environ, {"ASF_BOT_TOKEN": "123:abc", "ASF_BOT_PASSWORD": "pw", "LANG": "C"}):
            env = dispatch.worker_env("w1-claude")
        self.assertEqual(sorted(k for k in env if k.startswith("ASF_BOT_")), [])
        self.assertEqual((env["LANG"], env["ASF_HUB_SESSION"]), ("C", "w1-claude"))


class FailingCommit:
    """A connection whose first COMMIT fails, as a busy or full disk would make it."""

    def __init__(self, db: sqlite3.Connection):
        self.db, self.failed = db, False

    def execute(self, sql: str, *args):  # noqa: ANN002 — passes the parameters through untouched
        if sql == "COMMIT" and not self.failed:
            self.failed = True
            raise sqlite3.OperationalError("disk I/O error")
        return self.db.execute(sql, *args)

    def __getattr__(self, name: str) -> object:
        return getattr(self.db, name)


class FailedCommitTest(unittest.TestCase):
    def test_the_next_write_works_after_a_commit_failed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mem = memory.Memory(Path(tmp.name) / "memory.db", clock=lambda: T0)
        self.addCleanup(mem.close)
        real = mem.db
        mem.db = FailingCommit(real)  # type: ignore[assignment]  # a test double with the connection's shape
        with self.assertRaises(sqlite3.OperationalError):
            with mem.tx():
                mem.insert_record("first", "semantic", SHOP, "agent:w0", 0.7)
        with mem.tx():
            mem.insert_record("second", "semantic", SHOP, "agent:w0", 0.7)
        mem.db = real
        self.assertEqual([r["text"] for r in real.execute("SELECT text FROM records")], ["second"])


if __name__ == "__main__":
    unittest.main()
