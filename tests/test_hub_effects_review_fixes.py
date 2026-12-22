"""Unconfirmed Antigravity receipts after review: the forge's merged MRs, empty answers, a denied repeat, flag forms."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
from asf_hub import acp, effects
from asf_hub.store import Hub

AGY_GATE = Path(_paths.CORE_SCRIPTS) / "agy-gate.py"
FAKE_CLI = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_CLI_LOG"
pwd >> "$FAKE_CLI_LOG.cwd"
case "$FAKE_CLI_MODE" in
  open) echo '[{"{field}": "{link}", "state": "{open}"}]' ;;
  merged) echo '[{"{field}": "{link}", "state": "{merged}"}]' ;;
  closed) echo '[{"{field}": "{link}", "state": "{closed}"}]' ;;
  blank) echo ;;
  null) echo null ;;
  none) echo '[]' ;;
  *) echo "401 Unauthorized: token glpat-abcdefghijklmnopqrstu rejected" >&2; exit 1 ;;
esac
"""
GLAB_LINK = "https://git.example.com/acme/api/-/merge_requests/7"
GH_LINK = "https://github.com/acme/api/pull/7"


class GateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.hub_dir = self.tmp / "hub"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.work = self.tmp / "work"
        (self.work / "sub").mkdir(parents=True)
        self.cli_log = self.tmp / "cli.log"
        self.mode = "none"
        for name, field, link, states in (("glab", "web_url", GLAB_LINK, ("opened", "merged", "closed")),
                                          ("gh", "url", GH_LINK, ("OPEN", "MERGED", "CLOSED"))):
            text = FAKE_CLI.replace("{field}", field).replace("{link}", link)
            for word, state in zip(("{open}", "{merged}", "{closed}"), states):
                text = text.replace(word, state)
            (self.bin / name).write_text(text, encoding="utf-8")
            (self.bin / name).chmod(0o755)

    def gate(self, payload: dict, *extra: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "ASF_HUB_SESSION"}
        env.update(ASF_HUB_DIR=str(self.hub_dir), ASF_HUB_SESSION="w1", PATH=str(self.bin),
                   FAKE_CLI_LOG=str(self.cli_log), FAKE_CLI_MODE=self.mode)
        return subprocess.run([sys.executable, str(AGY_GATE), *extra], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=30)

    def command(self, line: str) -> dict:
        return {"toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": line}},
                "cwd": str(self.work), "hookEventName": "PreToolUse"}

    def ran(self, call: dict, **post: object) -> None:
        self.gate({**call, "hookEventName": "PostToolUse", **post}, "--post")

    def repeat(self, call: dict) -> dict:
        return json.loads(self.gate(call).stdout)

    def row(self, key: str) -> dict:
        h = Hub(self.hub_dir / "hub.db")
        try:
            return effects.get(h, key)
        finally:
            h.close()

    def calls(self) -> list[str]:
        return self.cli_log.read_text(encoding="utf-8").splitlines() if self.cli_log.exists() else []


class ForgeAnswerTest(GateCase):
    def test_an_open_mr_counts_as_done(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "open"
        self.assertEqual(self.repeat(call)["decision"], "deny")
        self.assertEqual(self.calls(), ["mr list --source-branch f/y --all --output json -R acme/api"])

    def test_only_a_merged_mr_asks_the_owner_with_its_link(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "merged"
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn(GLAB_LINK, out["reason"])
        self.assertEqual(self.row("mr-create:acme/api:f/y")["state"], "unconfirmed")

    def test_only_a_merged_pull_request_asks_the_owner(self):
        call = self.command("gh pr create -R=acme/api --head=f/q")
        self.ran(call)
        self.mode = "merged"
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn(GH_LINK, out["reason"])
        self.assertEqual(self.calls(), ["pr list --head f/q --state all --json url,state -R acme/api"])

    def test_only_a_closed_mr_lets_the_call_run(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "closed"
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertNotIn("not confirmed", out["reason"])

    def test_an_empty_answer_is_no_mr(self):
        for mode in ("blank", "null"):
            with self.subTest(mode=mode):
                self.mode = "none"
                call = self.command(f"glab mr create -R acme/api -s f/{mode}")
                self.ran(call)
                self.mode = mode
                out = self.repeat(call)
                self.assertEqual(out["decision"], "force_ask")
                self.assertNotIn("not confirmed", out["reason"])

    def test_a_failed_check_masks_credentials(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "fail"
        out = self.repeat(call)
        self.assertIn("401 Unauthorized", out["reason"])
        self.assertNotIn("glpat-abcdefghijklmnopqrstu", out["reason"])


class CommandFormsTest(GateCase):
    def test_short_flags_joined_with_an_equals_sign(self):
        call = self.command("glab mr create -R=acme/api -s=f/y")
        self.ran(call)
        self.assertIsNotNone(self.row("mr-create:acme/api:f/y"))

    def test_a_fork_head_is_not_checked_and_asks(self):
        call = self.command("gh pr create -R acme/api --head someone:f/q")
        self.ran(call)
        self.mode = "open"
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not confirmed", out["reason"])
        self.assertEqual(self.calls(), [])

    def test_an_mr_without_a_known_branch_asks_without_a_check(self):
        call = self.command("glab mr create -R acme/api --fill")
        self.ran(call)
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not confirmed", out["reason"])
        self.assertEqual(self.calls(), [])

    def test_the_check_runs_in_the_folder_the_command_runs_in(self):
        call = self.command("cd sub && glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.repeat(call)
        cwd = Path(self.cli_log.with_name("cli.log.cwd").read_text(encoding="utf-8").strip())
        self.assertEqual(cwd.resolve(), (self.work / "sub").resolve())

    def test_an_output_that_is_not_json_asks(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        (self.bin / "glab").write_text("#!/bin/sh\necho 'Showing 0 merge requests'\n", encoding="utf-8")
        out = self.repeat(call)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not JSON", out["reason"])


class PostPayloadTest(GateCase):
    def test_a_denied_repeat_keeps_the_receipt(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.ran(call, error="permission check failed: user denied")
        self.assertEqual(self.row("mr-create:acme/api:f/y")["state"], "unconfirmed")

    def test_a_denied_repeat_keeps_a_done_receipt(self):
        call = self.command("glab mr note 3 -R acme/api -m hi")
        self.ran(call, tool_response="https://git.example.com/acme/api/-/merge_requests/3#note_1")
        self.ran(call, error="permission check failed: user denied")
        self.assertEqual(json.loads(self.gate(call).stdout)["decision"], "deny")

    def test_an_empty_tool_response_is_unconfirmed(self):
        for value in ("", None, {}, "  \n"):
            with self.subTest(value=value):
                call = self.command(f"glab mr note 5 -R acme/api -m '{value!r}'")
                self.ran(call, tool_response=value)
                key = effects.classify_agy(call["toolCall"], str(self.work))["key"]
                self.assertEqual(self.row(key)["state"], "unconfirmed")

    def test_an_unconfirmed_post_keeps_a_done_mr(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call, tool_response=GLAB_LINK)
        self.ran(call)
        self.assertEqual(self.row("mr-create:acme/api:f/y")["state"], "done")

    def test_a_tool_response_marked_as_an_error_fails(self):
        call = self.command("glab mr note 6 -R acme/api -m x")
        self.ran(call, tool_response={"isError": True, "content": "403"})
        key = effects.classify_agy(call["toolCall"], str(self.work))["key"]
        self.assertEqual(self.row(key)["state"], "failed")


class CheckUnitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = [effects.datetime(2026, 12, 22, 10, 0, tzinfo=effects.timezone.utc)]
        self.hub = Hub(Path(tmp.name) / "hub.db", clock=lambda: self.clock[0])
        self.addCleanup(self.hub.close)

    def test_an_unconfirmed_comment_stops_asking_after_a_day(self):
        note = effects.classify("mcp__gl__create_note", {"iid": 1, "body": "ping"})
        effects.record(self.hub, note, "w1", True, "", confirmed=False)
        self.assertEqual(effects.check(self.hub, note)["decision"], "ask")
        self.clock[0] += effects.CALL_REPEAT_AFTER + effects.timedelta(minutes=1)
        self.assertIsNone(effects.check(self.hub, note))

    def test_a_receipt_resolved_during_the_check_still_refuses(self):
        mr = effects.classify("Bash", {"command": "glab mr create -R acme/api -s f/y"}, "/w")
        effects.record(self.hub, mr, "w1", True, "", confirmed=False)

        def resolved_meanwhile(_check):
            self.hub.db.execute("DELETE FROM effects WHERE key = ?", (mr["key"],))
            return "open", GLAB_LINK

        with patch.object(effects, "find_mr", side_effect=resolved_meanwhile):
            out = effects.check(self.hub, mr)
        self.assertEqual(out["decision"], "duplicate")
        self.assertIn(GLAB_LINK, effects.reason(out))

    def test_a_receipt_changed_during_the_check_still_shows_the_link(self):
        mr = effects.classify("Bash", {"command": "glab mr create -R acme/api -s f/y"}, "/w")
        effects.record(self.hub, mr, "w1", True, "", confirmed=False)

        def changed_meanwhile(_check):
            self.hub.db.execute("UPDATE effects SET state = 'started', result = '' WHERE key = ?", (mr["key"],))
            return "open", GLAB_LINK

        with patch.object(effects, "find_mr", side_effect=changed_meanwhile):
            out = effects.check(self.hub, mr)
        self.assertIn(GLAB_LINK, effects.reason(out))

    def test_the_gate_hook_outlasts_the_check_and_two_git_calls(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = acp.write_gate(None, Path(tmp.name) / "g")
        hooks = json.loads((root / ".agents" / "hooks.json").read_text(encoding="utf-8"))[acp.GATE_HOOK]
        self.assertGreaterEqual(hooks["PreToolUse"][0]["hooks"][0]["timeout"],
                                effects.CHECK_TIMEOUT + 2 * effects.GIT_TIMEOUT + 5)


if __name__ == "__main__":
    unittest.main()
