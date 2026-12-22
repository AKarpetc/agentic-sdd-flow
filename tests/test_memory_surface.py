"""Memory through the asf-hub MCP server and the asf-hub memory CLI."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, consolidate, mcp, memory


class SurfaceCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.dir / "hub"), "ASF_MEMORY_DIR": str(self.dir / "mem"),
                                      "ASF_MEMORY_REPO": "acme-api"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ASF_HUB_SESSION", None)
        self.ids = 0

    def server(self) -> mcp.Server:
        srv = mcp.Server("w1-claude")
        self.addCleanup(srv.close)
        return srv

    def call(self, srv: mcp.Server, which: str, **arguments: object) -> dict:
        self.ids += 1
        reply = srv.handle({"jsonrpc": "2.0", "id": self.ids, "method": "tools/call",
                            "params": {"name": which, "arguments": arguments}})
        assert reply is not None
        return reply["result"]

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def consolidate_all_as_add(self) -> None:
        mem = memory.Memory()
        self.addCleanup(mem.close)
        ops = [{"candidate": c["id"], "op": "ADD", "reason": "new"} for c in mem.pending()]
        stdout = json.dumps({"structured_output": {"ops": ops}})
        consolidate.run(mem, runner=lambda argv, cwd, timeout, env: stdout)


class McpTest(SurfaceCase):
    def test_mcp_lists_the_three_memory_tools(self):
        srv = self.server()
        reply = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [t["name"] for t in reply["result"]["tools"]]
        for name in ("memory_recall", "memory_propose", "memory_forget"):
            self.assertIn(name, names)

    def test_mcp_propose_then_recall_after_a_fake_consolidation(self):
        srv = self.server()
        out = self.call(srv, "memory_propose", text="Tests need Docker running", kind="semantic", reason="ran them")
        self.assertFalse(out["isError"])
        self.assertTrue(out["content"][0]["text"].startswith("queued #"))
        self.consolidate_all_as_add()
        self.assertEqual(self.call(srv, "memory_recall", query="docker")["content"][0]["text"], "no matching memory")
        text = self.call(srv, "memory_recall", query="docker", all=True)["content"][0]["text"]
        self.assertRegex(text, r"\[m:\d+\] Tests need Docker running \(agent, \d{4}-\d{2}-\d{2}, unverified\)")

    def test_mcp_forget_refuses_an_owner_record(self):
        mem = memory.Memory()
        self.addCleanup(mem.close)
        rid = mem.add_owner("owner fact", memory.Scope("acme-api", ""))["id"]
        out = self.call(self.server(), "memory_forget", id=rid, reason="agent thinks so")
        self.assertTrue(out["isError"])
        self.assertEqual(mem.get(rid)["status"], "active")

    def test_mcp_recall_without_a_database_creates_none(self):
        text = self.call(self.server(), "memory_recall", query="docker")["content"][0]["text"]
        self.assertEqual(text, "no memory yet")
        self.assertFalse((self.dir / "mem" / "memory.db").exists())

    def test_mcp_propose_records_the_session_and_rejects_a_secret(self):
        srv = self.server()
        self.assertTrue(self.call(srv, "memory_propose", text="token: abcdef123", kind="semantic",
                                  reason="x")["isError"])
        self.call(srv, "memory_propose", text="Kiosk tests need a stand", kind="episodic", reason="seen")
        mem = memory.Memory()
        self.addCleanup(mem.close)
        [cand] = mem.pending()
        self.assertEqual((cand["session"], cand["kind"], cand["repo"]), ("w1-claude", "episodic", "acme-api"))


class CliTest(SurfaceCase):
    def test_cli_add_as_owner_goes_straight_in_and_without_it_is_queued(self):
        code, out, _ = self.run_cli("memory", "add", "Server builds with .NET 11 SDK", "--as", "owner")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^\[m:\d+\] Server builds with \.NET 11 SDK \(owner, ")
        code, out, _ = self.run_cli("memory", "add", "Kiosk tests need a stand")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("queued #"))
        code, out, _ = self.run_cli("memory", "list", "--json")
        self.assertEqual([r["source"] for r in json.loads(out)], ["owner"])

    def test_cli_context_prints_the_session_block(self):
        self.run_cli("memory", "add", "Server builds with .NET 11 SDK", "--as", "owner")
        code, out, _ = self.run_cli("memory", "context")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('<memory source="asf-hub" repo="acme-api">'))

    def test_cli_undo_restores_the_record(self):
        self.run_cli("memory", "add", "Server builds with .NET 11 SDK", "--as", "owner")
        rid = json.loads(self.run_cli("memory", "list", "--json")[1])[0]["id"]
        self.assertEqual(self.run_cli("memory", "forget", str(rid), "--reason", "test", "--as", "owner")[0], 0)
        op = json.loads(self.run_cli("memory", "ops", "--json")[1])[0]
        self.assertEqual(op["op"], "FORGET")
        self.assertEqual(self.run_cli("memory", "undo", str(op["id"]), "--as", "owner")[0], 0)
        code, out, _ = self.run_cli("memory", "show", str(rid), "--json")
        self.assertEqual(json.loads(out)["status"], "active")

    def test_cli_forget_of_an_owner_record_without_owner_fails(self):
        self.run_cli("memory", "add", "Server builds with .NET 11 SDK", "--as", "owner")
        rid = json.loads(self.run_cli("memory", "list", "--json")[1])[0]["id"]
        code, _, err = self.run_cli("memory", "forget", str(rid), "--reason", "test")
        self.assertEqual(code, 1)
        self.assertIn("owner records", err)

    def test_cli_recall_and_consolidate_background(self):
        self.run_cli("memory", "add", "Tests need Docker running", "--as", "owner")
        code, out, _ = self.run_cli("memory", "recall", "docker")
        self.assertEqual(code, 0)
        self.assertIn("Tests need Docker running", out)
        with patch.object(consolidate, "spawn_background") as spawn:
            self.assertEqual(self.run_cli("memory", "consolidate", "--background")[0], 0)
        spawn.assert_called_once()


if __name__ == "__main__":
    unittest.main()
