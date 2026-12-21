"""Session hub MCP server: JSON-RPC handshake, the nine hub tools, tool errors and the plugin registration."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import mcp, store

ENTRY = os.path.join(_paths.CORE_SCRIPTS, "asf-hub.py")


class McpTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        env = patch.dict(os.environ, {"ASF_HUB_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.ids = 0

    def server(self, default_name: str | None = None) -> mcp.Server:
        srv = mcp.Server(default_name)
        self.addCleanup(srv.close)
        return srv

    def call(self, srv: mcp.Server, which: str, **arguments: object) -> dict:
        self.ids += 1
        reply = srv.handle({"jsonrpc": "2.0", "id": self.ids, "method": "tools/call",
                            "params": {"name": which, "arguments": arguments}})
        self.assertIsNotNone(reply)
        return reply

    def text(self, reply: dict) -> str:
        return reply["result"]["content"][0]["text"]


class ProtocolTest(McpTestCase):
    def test_initialize_echoes_a_known_version_and_gives_instructions(self):
        reply = self.server().handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                      "params": {"protocolVersion": "2025-03-26"}})
        result = reply["result"]
        self.assertEqual(result["protocolVersion"], "2025-03-26")
        self.assertEqual(result["serverInfo"]["name"], "asf-hub")
        self.assertIn("hub_join", result["instructions"])
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})

    def test_initialize_falls_back_to_the_default_version(self):
        reply = self.server().handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                      "params": {"protocolVersion": "1999-01-01"}})
        self.assertEqual(reply["result"]["protocolVersion"], mcp.DEFAULT_VERSION)

    def test_notification_has_no_reply(self):
        self.assertIsNone(self.server().handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_unknown_method_is_method_not_found(self):
        reply = self.server().handle({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        self.assertEqual(reply["error"]["code"], -32601)

    def test_mcp_hub_post_mode(self):
        srv = self.server("o-claude")
        reply = self.call(srv, "hub_post", text="go", to="w-claude", kind="request", mode="steer")
        self.assertEqual(json.loads(self.text(reply))["mode"], "steer")
        tools = {t["name"]: t for t in mcp.tool_list("o-claude")}
        self.assertEqual(tools["hub_post"]["inputSchema"]["properties"]["mode"]["enum"], list(store.MODES))

    def test_tools_list_has_the_hub_and_memory_tools(self):
        reply = self.server().handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = reply["result"]["tools"]
        self.assertEqual(tuple(t["name"] for t in tools), mcp.TOOL_NAMES)
        self.assertEqual(len(mcp.TOOL_NAMES), 14)
        join = next(t for t in tools if t["name"] == "hub_join")
        self.assertEqual(join["inputSchema"]["properties"]["tool"]["enum"], list(store.TOOLS))
        self.assertEqual(join["inputSchema"]["required"], ["name", "tool"])
        post = next(t for t in tools if t["name"] == "hub_post")
        self.assertNotIn("notify", post["inputSchema"]["properties"])

    def test_tools_list_drops_name_from_required_with_a_default_name(self):
        reply = self.server("acme-be-claude").handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        join = next(t for t in reply["result"]["tools"] if t["name"] == "hub_join")
        self.assertEqual(join["inputSchema"]["required"], ["tool"])

    def test_unknown_tool_is_error(self):
        reply = self.call(self.server(), "hub_teleport", name="a-claude")
        self.assertEqual(reply["error"]["code"], -32602)
        self.assertIn("hub_teleport", reply["error"]["message"])


class ToolsTest(McpTestCase):
    def test_join_then_post_then_read_round_trip(self):
        srv = self.server()
        joined = self.call(srv, "hub_join", name="acme-be-claude", tool="claude", project="acme")
        self.assertFalse(joined["result"]["isError"])
        self.assertEqual(json.loads(self.text(joined))["name"], "acme-be-claude")
        self.call(srv, "hub_join", name="acme-fe-codex", tool="codex")
        posted = self.call(srv, "hub_post", name="acme-be-claude", text="API is live", to="acme-fe-codex",
                           kind="event", ref="ABC-1")
        self.assertFalse(posted["result"]["isError"])
        got = self.text(self.call(srv, "hub_read", name="acme-fe-codex"))
        first, body = got.split("\n", 1)
        self.assertEqual(first, "personal unread: 1")
        messages = json.loads(body)
        self.assertEqual([(m["sender"], m["kind"], m["text"]) for m in messages],
                         [("acme-be-claude", "event", "API is live")])
        again = self.text(self.call(srv, "hub_read", name="acme-fe-codex"))
        self.assertEqual(again.split("\n", 1)[0], "personal unread: 0")

    def test_status_who_and_locks(self):
        srv = self.server()
        self.call(srv, "hub_join", name="a-claude", tool="claude")
        status = json.loads(self.text(self.call(srv, "hub_set_status", name="a-claude", state="blocked",
                                                status="waiting for review")))
        self.assertEqual((status["state"], status["status"]), ("blocked", "waiting for review"))
        one = json.loads(self.text(self.call(srv, "hub_get_status", name="a-claude")))
        self.assertEqual([s["name"] for s in one], ["a-claude"])
        who = json.loads(self.text(self.call(srv, "hub_who")))
        self.assertEqual([s["presence"] for s in who], ["online"])
        lock = json.loads(self.text(self.call(srv, "hub_claim", name="a-claude", key="ticket:ABC-1", note="build")))
        self.assertEqual((lock["key"], lock["owner"]), ("ticket:ABC-1", "a-claude"))
        self.assertEqual([lk["key"] for lk in json.loads(self.text(self.call(srv, "hub_locks")))], ["ticket:ABC-1"])
        released = json.loads(self.text(self.call(srv, "hub_release", name="a-claude", key="ticket:ABC-1")))
        self.assertEqual(released["released"], "ticket:ABC-1")
        self.assertEqual(json.loads(self.text(self.call(srv, "hub_locks"))), [])

    def test_default_name_is_used_when_name_is_omitted(self):
        srv = self.server("acme-be-claude")
        self.call(srv, "hub_join", tool="claude")
        posted = json.loads(self.text(self.call(srv, "hub_post", text="hello")))
        self.assertEqual(posted["sender"], "acme-be-claude")

    def test_missing_name_without_default_is_tool_error(self):
        reply = self.call(self.server(), "hub_post", text="hello")
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("'name'", self.text(reply))

    def test_busy_claim_is_tool_error(self):
        srv = self.server()
        self.call(srv, "hub_join", name="a-claude", tool="claude")
        self.call(srv, "hub_join", name="b-codex", tool="codex")
        self.call(srv, "hub_claim", name="a-claude", key="ticket:ABC-1")
        reply = self.call(srv, "hub_claim", name="b-codex", key="ticket:ABC-1")
        self.assertEqual(set(reply["result"]), {"content", "isError"})
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["content"][0]["type"], "text")
        self.assertIn("a-claude", self.text(reply))

    def test_hub_error_is_tool_error(self):
        reply = self.call(self.server(), "hub_join", name="a-claude", tool="emacs")
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("emacs", self.text(reply))

    def test_hub_is_opened_through_the_factory(self):
        opened = []

        def factory() -> store.Hub:
            hub = store.Hub(Path(self.dir) / "other.db")
            opened.append(hub)
            return hub

        srv = mcp.Server(None, hub_factory=factory)
        self.addCleanup(srv.close)
        self.call(srv, "hub_join", name="a-claude", tool="claude")
        self.call(srv, "hub_who")
        self.assertEqual(len(opened), 1)
        self.assertEqual([s["name"] for s in opened[0].sessions()], ["a-claude"])


class ServeTest(McpTestCase):
    def test_serve_answers_each_line_and_skips_notifications(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        stdin = io.BytesIO(("\n".join(json.dumps(m) for m in lines) + "\nnot json\n").encode())
        stdout = io.StringIO()
        srv = self.server()
        srv.serve_stream(stdin, stdout)
        replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, None])
        self.assertEqual(replies[2]["error"]["code"], -32700)

    def test_empty_batch_is_invalid_request(self):
        stdout = io.StringIO()
        self.server().serve_stream(io.BytesIO(b"[]\n"), stdout)
        reply = json.loads(stdout.getvalue())
        self.assertEqual((reply["id"], reply["error"]["code"]), (None, -32600))

    def test_closed_stdout_ends_the_server_quietly(self):
        read_end, write_end = os.pipe()
        os.close(read_end)
        env = dict(os.environ, ASF_HUB_DIR=self.dir)
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        proc = subprocess.Popen([sys.executable, ENTRY, "mcp"], stdin=subprocess.PIPE, stdout=write_end,
                                stderr=subprocess.PIPE, env=env)
        os.close(write_end)
        _, err = proc.communicate(line.encode() * 3, timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        self.assertNotIn(b"Traceback", err)
        self.assertNotIn(b"BrokenPipe", err)
        self.assertNotIn(b"Broken pipe", err)

    def test_default_name_comes_from_env(self):
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "hub_join", "arguments": {"tool": "codex"}}}]
        env = dict(os.environ, ASF_HUB_DIR=self.dir, ASF_HUB_SESSION="acme-fe-codex")
        proc = subprocess.run([sys.executable, ENTRY, "mcp"], input="".join(json.dumps(r) + "\n" for r in requests),
                              capture_output=True, text=True, env=env, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertFalse(replies[1]["result"]["isError"], replies[1])
        hub = store.Hub()
        self.addCleanup(hub.close)
        self.assertEqual([(s["name"], s["tool"]) for s in hub.sessions()], [("acme-fe-codex", "codex")])

    def test_bad_env_session_name_is_a_clear_error(self):
        env = dict(os.environ, ASF_HUB_DIR=self.dir, ASF_HUB_SESSION="-bad name")
        proc = subprocess.run([sys.executable, ENTRY, "mcp"], input="", capture_output=True, text=True, env=env,
                              timeout=30, check=False)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error:", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class RegistrationTest(unittest.TestCase):
    def test_mcp_json_registers_asf_hub(self):
        with open(os.path.join(_paths.CORE_ROOT, ".mcp.json"), encoding="utf-8") as handle:
            servers = json.load(handle)["mcpServers"]
        self.assertEqual(servers["asf-hub"], {"command": "python3",
                                              "args": ["${CLAUDE_PLUGIN_ROOT}/scripts/asf-hub.py", "mcp"]})


if __name__ == "__main__":
    unittest.main()
