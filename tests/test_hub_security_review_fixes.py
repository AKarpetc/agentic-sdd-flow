"""Hub security review findings: who may answer a permission or instruct a worker, the gate's own files and the
commands it missed, a broken pattern, credentials on their way to Telegram, buttons pressed in a group chat."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, dispatch, gate, permits, redact
from asf_hub.store import Hub, HubError
from test_hub_bot import OWNER_CHAT, BotCase
from test_hub_permits import ORCH, WORKER, add_run


class HubCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.hub = Hub(self.tmp / "hub.db")
        self.addCleanup(self.hub.close)
        self.wrun = add_run(self.hub)


class PermitDeciderTest(HubCase):
    def test_a_worker_cannot_answer_a_permission_request(self):
        p = permits.ask(self.hub, self.wrun, "git push")
        sibling = add_run(self.hub, name="acme-abc-2-claude")
        for who in (WORKER, sibling["name"]):
            with self.subTest(who=who), self.assertRaisesRegex(HubError, "owner or the orchestrator"):
                permits.decide(self.hub, p["id"], True, who)
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "pending")

    def test_the_owner_and_the_orchestrator_can(self):
        first, second = permits.ask(self.hub, self.wrun, "git push"), permits.ask(self.hub, self.wrun, "git merge")
        self.assertEqual(permits.decide(self.hub, first["id"], True, "owner")["state"], "allowed")
        self.assertEqual(permits.decide(self.hub, second["id"], False, ORCH)["state"], "denied")


class TellSenderTest(HubCase):
    def test_another_worker_cannot_instruct_a_worker(self):
        add_run(self.hub, name="acme-abc-2-claude")
        with self.assertRaisesRegex(HubError, "launched by"):
            dispatch.tell(self.hub, WORKER, "acme-abc-2-claude", "push now")

    def test_its_orchestrator_can(self):
        self.assertEqual(dispatch.tell(self.hub, WORKER, ORCH, "add a test")["how"], "message")


class GateFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.home / ".agentic-sdd-flow" / "hub")})
        env.start()
        self.addCleanup(env.stop)

    def test_the_patterns_live_outside_the_folder_agy_may_write(self):
        root = acp.write_gate({"commands": ["x"]}, acp.gate_dir("acme"))
        self.assertFalse((root / "ask.json").exists())
        hooks = (root / ".agents" / "hooks.json").read_text(encoding="utf-8")
        config = json.loads(hooks)[acp.GATE_HOOK]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertNotIn(str(root) + "/", config.split("--config", 1)[1])

    def test_a_tampered_hook_file_is_rewritten_at_launch(self):
        root = acp.write_gate(None, acp.gate_dir("acme"))
        (root / ".agents" / "hooks.json").write_text("{}", encoding="utf-8")
        acp.ensure_gate(["agy", "acp", "--add-dir", str(root)])
        self.assertIn("agy-gate.py", (root / ".agents" / "hooks.json").read_text(encoding="utf-8"))

    def test_a_call_that_touches_the_hub_folder_asks_the_owner(self):
        protected = [str(self.home / ".agentic-sdd-flow")]
        ask = gate.merge_ask(None)
        for call in ({"name": "run_command", "args": {"CommandLine": f"sqlite3 {protected[0]}/hub/hub.db 'delete'"}},
                     {"name": "run_command", "args": {"CommandLine": "echo {} > ~/.agentic-sdd-flow/agy-gate/x"}},
                     {"name": "write_to_file", "args": {"TargetFile": f"{protected[0]}/agy-gate/acme.ask.json"}}):
            with self.subTest(call=call):
                out = gate.decision({"toolCall": call}, ask, protected=protected, home=str(self.home))
                self.assertEqual((out or {}).get("decision"), "force_ask")
        work = {"name": "write_to_file", "args": {"TargetFile": "/work/acme/src/app.py"}}
        self.assertIsNone(gate.decision({"toolCall": work}, ask, protected=protected, home=str(self.home)))


class GateCommandsTest(unittest.TestCase):
    def asks(self, command: str, ask: dict | None = None) -> bool:
        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
        return gate.decision(payload, ask or gate.merge_ask(None)) is not None

    def test_joined_values_other_options_and_comments_ask(self):
        for command in ("git -C/work/acme push", "git --git-dir /work/.git push", "npm --prefix pkg publish",
                        "cargo --locked publish", "dotnet --verbosity q nuget push x.nupkg", "gh pr comment 5 -b hi",
                        "glab mr note 5 -m hi", "glab -R acme/api issue note 3 -m x", "asf-hub permit 4 allow --as w1",
                        "asf-hub stop acme-abc-2-claude --as w1"):
            with self.subTest(command=command):
                self.assertTrue(self.asks(command))

    def test_a_broken_pattern_falls_back_to_the_defaults(self):
        ask = gate.merge_ask({"commands": ["git push(", "["]})
        self.assertTrue(self.asks("git push origin main", ask))


class TelegramMaskTest(BotCase):
    def test_credentials_are_masked_before_they_reach_telegram(self):
        self.bot.send("push failed: https://deploy:s3cretpw@git.example.com/repo.git PGPASSWORD=hunter2 "
                      "token xoxb-1234567890-abcdef")
        text = " ".join(p["text"] for m, p in self.tg.calls if m == "sendMessage")
        for secret in ("s3cretpw", "hunter2", "xoxb-1234567890-abcdef"):
            self.assertNotIn(secret, text)

    def test_mask_covers_the_shapes_contains_secret_knows(self):
        for text in ("PGPASSWORD=hunter2", "GITLAB_TOKEN=abc123456789", "AKIAABCDEFGHIJKLMNOP",
                     "Authorization: Bearer abcdefghijklmnop"):
            with self.subTest(text=text):
                self.assertFalse(redact.contains_secret(redact.mask(text)))


class GroupChatButtonTest(BotCase):
    def test_a_button_pressed_by_someone_else_in_a_group_is_ignored(self):
        run = add_run(self.hub)
        p = permits.ask(self.hub, run, "git push")
        self.tg.queue.append({"update_id": 50, "callback_query": {
            "id": "cb50", "from": {"id": 999}, "data": f"perm:{p['id']}:deny",
            "message": {"message_id": 9, "chat": {"id": OWNER_CHAT}}}})
        self.bot.poll_once(timeout=0)
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "pending")


class TellOwnerTest(HubCase):
    def test_the_owner_instructs_a_worker_without_joining_as_human(self):
        self.assertEqual(dispatch.tell(self.hub, WORKER, "owner", "add a test")["how"], "message")


class GateBoundaryTest(unittest.TestCase):
    PROTECTED = ["/home/dev/.agentic-sdd-flow/hub"]

    def decide(self, call: dict) -> dict | None:
        return gate.decision({"toolCall": call}, gate.merge_ask(None), protected=self.PROTECTED, home="/home/dev")

    def test_file_contents_and_a_longer_folder_name_do_not_ask(self):
        doc = {"name": "write_to_file", "args": {"TargetFile": "/work/acme/docs/hub.md",
                                                  "CodeContent": "The hub lives in ~/.agentic-sdd-flow/hub/hub.db.\n"}}
        self.assertIsNone(self.decide(doc))
        other = {"name": "run_command", "args": {"CommandLine": "ls /home/dev/.agentic-sdd-flow/hub-final"}}
        self.assertIsNone(self.decide(other))

    def test_the_folder_itself_asks(self):
        for line in ("ls ~/.agentic-sdd-flow/hub", "sqlite3 /home/dev/.agentic-sdd-flow/hub/hub.db 'x'",
                     'cat "$HOME/.agentic-sdd-flow/hub/hub.db"'):
            with self.subTest(line=line):
                self.assertIsNotNone(self.decide({"name": "run_command", "args": {"CommandLine": line}}))

    def test_hub_subcommands_ask_only_in_the_subcommand_position(self):
        def asks(line: str) -> bool:
            return gate.decision({"toolCall": {"name": "run_command", "args": {"CommandLine": line}}},
                                 gate.merge_ask(None)) is not None
        self.assertTrue(asks("asf-hub --json stop acme-abc-2-claude --as w1"))
        for line in ('asf-hub post --as w1 "need to stop and tell the owner"', "grep stop scripts/asf-hub.py"):
            with self.subTest(line=line):
                self.assertFalse(asks(line))


class LegacyAskTest(unittest.TestCase):
    def test_patterns_from_the_old_place_are_kept_on_the_first_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "gate"
            (root / ".agents").mkdir(parents=True)
            (root / "ask.json").write_text(json.dumps({"commands": [r"\bmake\s+release\b"]}), encoding="utf-8")
            acp.ensure_gate(["agy", "acp", "--add-dir", str(root)])
            self.assertFalse((root / "ask.json").exists())
            ask = json.loads(acp.ask_path(root).read_text(encoding="utf-8"))
            self.assertEqual(ask["commands"], [r"\bmake\s+release\b"])


if __name__ == "__main__":
    unittest.main()
