"""Side-effect receipts: a worker's repeated MR or comment is refused, an unfinished one needs a check first."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths
from asf_hub import cli, effects, gate
from asf_hub.store import Hub

CLAUDE_HOOK = Path(_paths.CORE_SCRIPTS) / "hub-effects.py"
AGY_GATE = Path(_paths.CORE_SCRIPTS) / "agy-gate.py"
HOOKS = Path(_paths.CORE_ROOT) / "hooks" / "hooks.json"


class ClassifyTest(unittest.TestCase):
    def test_mcp_mr_create_is_keyed_by_project_and_source_branch(self):
        a = effects.classify("mcp__gl__create_merge_request", {"project_id": "acme/api", "source_branch": "f/x",
                                                               "title": "First"})
        b = effects.classify("mcp__gl__create_merge_request", {"project_id": "acme/api", "source_branch": "f/x",
                                                               "title": "Second try"})
        self.assertEqual(a["kind"], "mr-create")
        self.assertEqual(a["key"], b["key"])
        self.assertEqual(a["key"], "mr-create:acme/api:f/x")

    def test_other_mcp_writes_are_keyed_by_exact_arguments(self):
        a = effects.classify("mcp__gl__create_note", {"iid": 12, "body": "LGTM"})
        b = effects.classify("mcp__gl__create_note", {"body": "LGTM", "iid": 12})
        c = effects.classify("mcp__gl__create_note", {"iid": 12, "body": "LGTM!"})
        self.assertEqual(a["key"], b["key"])
        self.assertNotEqual(a["key"], c["key"])
        self.assertEqual(a["kind"], "call")

    def test_reads_and_the_hub_itself_are_not_effects(self):
        self.assertIsNone(effects.classify("mcp__gl__get_merge_request", {"iid": 12}))
        self.assertIsNone(effects.classify("mcp__asf-hub__hub_post", {"text": "x"}))
        self.assertIsNone(effects.classify("Bash", {"command": "git status"}))
        self.assertIsNone(effects.classify("Edit", {"file_path": "/w/a.py"}))

    def test_cli_mr_create_uses_the_given_or_current_branch(self):
        got = effects.classify("Bash", {"command": "glab mr create --fill --source-branch feature/A -y"}, "/w/api")
        self.assertEqual(got["key"], "mr-create:/w/api:feature/A")
        with patch.object(effects, "current_branch", lambda cwd: "feature/B"):
            got = effects.classify("Bash", {"command": "cd /w/api && gh pr create --fill"}, "/w/api")
        self.assertEqual(got["key"], "mr-create:/w/api:feature/B")

    def test_cli_comment_is_keyed_by_the_command(self):
        a = effects.classify("Bash", {"command": "glab mr note 12 -m 'LGTM'"}, "/w")
        self.assertEqual(a["kind"], "call")
        self.assertIsNotNone(effects.classify("Bash", {"command": "gh pr comment 5 --body ok"}, "/w"))

    def test_agy_calls_classify_the_same(self):
        got = effects.classify_agy({"name": "call_mcp_tool", "args": {
            "ServerName": "gl", "ToolName": "create_merge_request",
            "Arguments": {"project_id": "acme/api", "source_branch": "f/x"}}}, "/w")
        self.assertEqual(got["key"], "mr-create:acme/api:f/x")
        got = effects.classify_agy({"name": "run_command", "args": {"CommandLine": "glab mr create -s f/y"}}, "/w")
        self.assertEqual(got["key"], "mr-create:/w:f/y")


class ReviewClassifyTest(unittest.TestCase):
    def test_a_mention_of_the_command_is_not_an_effect(self):
        for command in ('grep -rn "glab mr create" docs/', 'git commit -m "docs: gh pr comment"',
                        "echo 'glab mr create -s f/x'", "cat notes.txt | grep 'gh pr create'"):
            with self.subTest(command=command):
                self.assertIsNone(effects.classify("Bash", {"command": command}, "/w"))

    def test_the_command_counts_after_cd_env_and_other_commands(self):
        with patch.object(effects, "repo_id", lambda cwd: f"repo@{cwd}"):
            got = effects.classify("Bash", {"command": "cd /w/api && GITLAB_HOST=x glab mr create --source-branch=f/x"},
                                   "/w")
        self.assertEqual(got["key"], "mr-create:repo@/w/api:f/x")

    def test_repo_flag_and_remote_identify_the_project(self):
        got = effects.classify("Bash", {"command": "glab mr create -R acme/api -s f/x"}, "/w")
        self.assertEqual(got["key"], "mr-create:acme/api:f/x")
        with patch.object(effects, "repo_id", lambda cwd: "git.example.com/acme/api"):
            a = effects.classify("Bash", {"command": "glab mr create -s f/x --title One"}, "/w/one")
            b = effects.classify("Bash", {"command": "glab mr create -s f/x --title Two"}, "/w/two")
        self.assertEqual(a["key"], b["key"])

    def test_remote_urls_normalise_to_host_and_path(self):
        for url in ("git@git.example.com:acme/api.git", "https://user:pw@git.example.com/acme/api.git",
                    "ssh://git@git.example.com/acme/api"):
            with self.subTest(url=url):
                self.assertEqual(effects.normalize_remote(url), "git.example.com/acme/api")

    def test_an_mr_without_a_known_branch_gets_a_coarse_key_not_a_title_hash(self):
        with patch.object(effects, "current_branch", lambda cwd: ""), \
                patch.object(effects, "repo_id", lambda cwd: "acme/api"):
            a = effects.classify("Bash", {"command": "glab mr create --title One"}, "/w")
            b = effects.classify("Bash", {"command": "glab mr create --title Two"}, "/w")
        self.assertEqual(a["key"], b["key"])
        self.assertEqual(a["kind"], "mr-create")

    def test_more_mcp_project_fields(self):
        got = effects.classify("mcp__gh__create_pull_request", {"owner": "acme", "repo": "api", "head": "f/x"})
        self.assertEqual(got["key"], "mr-create:acme/api:f/x")
        got = effects.classify("mcp__gl__create_merge_request", {"id": 42, "source_branch": "f/x"})
        self.assertEqual(got["key"], "mr-create:42:f/x")


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Hub(Path(tmp.name) / "hub.db")
        self.addCleanup(self.hub.close)
        self.eff = effects.classify("mcp__gl__create_merge_request", {"project_id": "acme/api",
                                                                      "source_branch": "f/x"})

    def test_first_call_proceeds_and_done_refuses_the_repeat_with_the_result(self):
        self.assertEqual(effects.begin(self.hub, self.eff, "w1")["decision"], "proceed")
        effects.finish(self.hub, self.eff["key"], True, 'created {"web_url": "https://git.example.com/acme/api/-/merge_requests/12"}')
        again = effects.begin(self.hub, self.eff, "w1")
        self.assertEqual(again["decision"], "duplicate")
        self.assertIn("https://git.example.com/acme/api/-/merge_requests/12", effects.reason(again))

    def test_unfinished_call_is_outcome_unknown_until_resolved(self):
        effects.begin(self.hub, self.eff, "w1")
        again = effects.begin(self.hub, self.eff, "w2")
        self.assertEqual(again["decision"], "unknown")
        self.assertIn(f"asf-hub effect resolve {self.eff['key']} done|absent", effects.reason(again))
        effects.resolve(self.hub, self.eff["key"], "absent", "w2")
        self.assertEqual(effects.begin(self.hub, self.eff, "w2")["decision"], "proceed")

    def test_failed_call_may_be_retried(self):
        effects.begin(self.hub, self.eff, "w1")
        effects.finish(self.hub, self.eff["key"], False, "403 Forbidden")
        self.assertEqual(effects.begin(self.hub, self.eff, "w1")["decision"], "proceed")

    def test_resolve_done_records_the_result(self):
        effects.begin(self.hub, self.eff, "w1")
        effects.resolve(self.hub, self.eff["key"], "done", "owner", "https://x/12")
        self.assertIn("https://x/12", effects.reason(effects.begin(self.hub, self.eff, "w1")))


class ReviewLifecycleTest(LifecycleTest):
    def test_finish_by_call_id_closes_the_effect_whatever_the_key_now_is(self):
        effects.begin(self.hub, self.eff, "w1", call_id="toolu_1")
        effects.finish(self.hub, None, True, "https://x/12", call_id="toolu_1")
        self.assertEqual(effects.get(self.hub, self.eff["key"])["state"], "done")

    def test_a_cli_mr_that_exits_0_without_a_link_stays_unknown(self):
        cli = effects.classify("Bash", {"command": "glab mr create -s f/x -R acme/api | tee out.txt"}, "/w")
        effects.begin(self.hub, cli, "w1", call_id="toolu_2")
        effects.finish(self.hub, cli["key"], True, "", call_id="toolu_2")
        again = effects.begin(self.hub, cli, "w1")
        self.assertEqual(again["decision"], "unknown")
        self.assertIn("without a link", effects.reason(again))

    def test_a_cli_mr_with_its_link_is_done(self):
        cli = effects.classify("Bash", {"command": "glab mr create -s f/x -R acme/api"}, "/w")
        effects.begin(self.hub, cli, "w1")
        effects.finish(self.hub, cli["key"], True, "https://git.example.com/acme/api/-/merge_requests/3\n")
        self.assertEqual(effects.get(self.hub, cli["key"])["state"], "done")

    def test_a_stale_started_call_may_run_again(self):
        clock = [effects.datetime(2026, 12, 21, 10, 0, tzinfo=effects.timezone.utc)]
        self.hub.clock = lambda: clock[0]
        effects.begin(self.hub, self.eff, "w1")
        self.assertEqual(effects.begin(self.hub, self.eff, "w1")["decision"], "unknown")
        clock[0] += effects.timedelta(minutes=16)
        self.assertEqual(effects.begin(self.hub, self.eff, "w1")["decision"], "proceed")

    def test_a_done_comment_may_repeat_after_a_day_an_mr_never(self):
        clock = [effects.datetime(2026, 12, 21, 10, 0, tzinfo=effects.timezone.utc)]
        self.hub.clock = lambda: clock[0]
        note = effects.classify("mcp__gl__create_note", {"iid": 1, "body": "ping"})
        for e in (note, self.eff):
            effects.begin(self.hub, e, "w1")
            effects.finish(self.hub, e["key"], True, "ok")
        clock[0] += effects.timedelta(hours=25)
        self.assertEqual(effects.begin(self.hub, note, "w1")["decision"], "proceed")
        dup = effects.begin(self.hub, self.eff, "w1")
        self.assertEqual(dup["decision"], "duplicate")
        self.assertIn("closed", effects.reason(dup))

    def test_a_worker_cannot_resolve_its_own_effect(self):
        self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, cwd, argv, started_at) "
                            "VALUES ('w1', 'claude', 'orch', '/w', '[]', 't')")
        effects.begin(self.hub, self.eff, "w1")
        with self.assertRaisesRegex(effects.HubError, "orchestrator or the owner"):
            effects.resolve(self.hub, self.eff["key"], "absent", "w1")
        self.assertIn("ask your orchestrator", effects.reason(effects.begin(self.hub, self.eff, "w1")))
        effects.resolve(self.hub, self.eff["key"], "absent", "orch")


class HookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub_dir = Path(tmp.name) / "hub"

    def env(self, session: str | None = "w1") -> dict:
        env = {k: v for k, v in os.environ.items() if k != "ASF_HUB_SESSION"}
        env["ASF_HUB_DIR"] = str(self.hub_dir)
        if session:
            env["ASF_HUB_SESSION"] = session
        return env

    def claude(self, payload: dict, session: str | None = "w1") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLAUDE_HOOK)], input=json.dumps(payload), capture_output=True,
                              text=True, env=self.env(session), timeout=30)

    def test_claude_hook_refuses_a_repeated_mr(self):
        call = {"tool_name": "mcp__gl__create_merge_request", "cwd": "/w",
                "tool_input": {"project_id": "acme/api", "source_branch": "f/x"}}
        self.assertEqual(self.claude({**call, "hook_event_name": "PreToolUse"}).stdout, "")
        self.claude({**call, "hook_event_name": "PostToolUse", "tool_response": {"web_url": "https://x/mr/12"}})
        out = self.claude({**call, "hook_event_name": "PreToolUse"})
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("https://x/mr/12", decision["permissionDecisionReason"])

    def test_claude_hook_failure_allows_a_retry(self):
        call = {"tool_name": "mcp__gl__create_note", "cwd": "/w", "tool_input": {"iid": 1, "body": "hi"}}
        self.claude({**call, "hook_event_name": "PreToolUse"})
        self.claude({**call, "hook_event_name": "PostToolUseFailure", "error": "timeout"})
        self.assertEqual(self.claude({**call, "hook_event_name": "PreToolUse"}).stdout, "")

    def test_claude_hook_outside_a_hub_session_does_nothing(self):
        call = {"tool_name": "mcp__gl__create_note", "cwd": "/w", "tool_input": {"iid": 1, "body": "hi"},
                "hook_event_name": "PreToolUse"}
        out = self.claude(call, session=None)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertFalse(self.hub_dir.exists())

    def test_agy_gate_refuses_a_repeat_before_asking_the_owner(self):
        call = {"toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": "glab mr create -s f/y"}},
                "cwd": "/w", "hookEventName": "PreToolUse"}
        run = lambda payload, *extra: subprocess.run(  # noqa: E731
            [sys.executable, str(AGY_GATE), *extra], input=json.dumps(payload), capture_output=True, text=True,
            env=self.env(), timeout=30)
        self.assertEqual(json.loads(run(call).stdout)["decision"], "force_ask")
        self.assertEqual(run({**call, "hookEventName": "PostToolUse", "tool_response": "https://x/mr/4"},
                             "--post").stdout, "")
        again = json.loads(run(call).stdout)
        self.assertEqual(again["decision"], "deny")
        self.assertIn("already done", again["reason"])

    def test_agy_failed_call_allows_a_retry(self):
        call = {"toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": "glab mr create -s f/z"}},
                "cwd": "/w", "hookEventName": "PreToolUse"}
        run = lambda payload, *extra: subprocess.run(  # noqa: E731
            [sys.executable, str(AGY_GATE), *extra], input=json.dumps(payload), capture_output=True, text=True,
            env=self.env(), timeout=30)
        run(call)
        run({**call, "hookEventName": "PostToolUse", "error": "permission check failed: user denied"}, "--post")
        self.assertEqual(json.loads(run(call).stdout)["decision"], "force_ask")

    def test_agy_records_only_after_the_call_ran(self):
        call = {"toolCall": {"id": "c7", "name": "call_mcp_tool", "args": {
            "ServerName": "gl", "ToolName": "create_note", "Arguments": {"iid": 3, "body": "hi"}}},
            "cwd": "/w", "hookEventName": "PreToolUse"}
        run = lambda payload, *extra: subprocess.run(  # noqa: E731
            [sys.executable, str(AGY_GATE), *extra], input=json.dumps(payload), capture_output=True, text=True,
            env=self.env(), timeout=30)
        for _ in range(2):
            self.assertNotIn("not confirmed", json.loads(run(call).stdout)["reason"])
        run({**call, "hookEventName": "PostToolUse"}, "--post")
        self.assertIn("not confirmed", json.loads(run(call).stdout)["reason"])

    def test_claude_post_finds_the_call_by_its_id(self):
        pre = {"tool_name": "Bash", "cwd": "/w", "tool_use_id": "toolu_9", "hook_event_name": "PreToolUse",
               "tool_input": {"command": "glab mr create -R acme/api -s f/q"}}
        self.claude(pre)
        self.claude({**pre, "hook_event_name": "PostToolUse", "tool_input": {"command": "true"},
                     "tool_response": {"stdout": "https://x/mr/5"}})
        out = json.loads(self.claude(pre).stdout)["hookSpecificOutput"]
        self.assertIn("https://x/mr/5", out["permissionDecisionReason"])

    def test_hooks_json_binds_claude_effects(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            groups = [g for g in hooks[event] if any("hub-effects.py" in h["command"] for h in g["hooks"])]
            with self.subTest(event=event):
                self.assertEqual([g.get("matcher") for g in groups], ["Bash|mcp__.*"])

    def test_the_agy_gate_folder_binds_post_tool_use(self):
        from asf_hub import acp
        root = acp.write_gate(None, Path(tempfile.mkdtemp()) / "g")
        hooks = json.loads((root / ".agents" / "hooks.json").read_text(encoding="utf-8"))[acp.GATE_HOOK]
        self.assertIn("PostToolUse", hooks)
        self.assertIn("--post", hooks["PostToolUse"][0]["hooks"][0]["command"])


FAKE_CLI = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_CLI_LOG"
case "$FAKE_CLI_MODE" in
  found) printf '%s\\n' '[{"{field}": "{link}"}]' ;;
  none) echo '[]' ;;
  *) echo "dial tcp: lookup git.example.com: no such host" >&2; exit 1 ;;
esac
"""


class AgyUnconfirmedTest(unittest.TestCase):
    """agy reports no result after a call: the receipt stays unconfirmed and its repeat checks the target."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.hub_dir = self.tmp / "hub"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.cli_log = self.tmp / "cli.log"
        self.mode = "none"
        for name, field, link in (("glab", "web_url", "https://git.example.com/acme/api/-/merge_requests/7"),
                                  ("gh", "url", "https://github.com/acme/api/pull/7")):
            path = self.bin / name
            path.write_text(FAKE_CLI.replace("{field}", field).replace("{link}", link), encoding="utf-8")
            path.chmod(0o755)

    def run_gate(self, payload: dict, *extra: str, path: str | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "ASF_HUB_SESSION"}
        env.update(ASF_HUB_DIR=str(self.hub_dir), ASF_HUB_SESSION="w1", PATH=path or str(self.bin),
                   FAKE_CLI_LOG=str(self.cli_log), FAKE_CLI_MODE=self.mode)
        return subprocess.run([sys.executable, str(AGY_GATE), *extra], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=30)

    def command(self, line: str) -> dict:
        return {"toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": line}},
                "cwd": str(self.work), "hookEventName": "PreToolUse"}

    def ran(self, call: dict) -> None:
        self.run_gate({**call, "hookEventName": "PostToolUse"}, "--post")

    def state(self, key: str) -> str:
        h = Hub(self.hub_dir / "hub.db")
        try:
            return effects.get(h, key)["state"]
        finally:
            h.close()

    def test_a_call_agy_reports_without_a_result_is_unconfirmed(self):
        self.ran(self.command("glab mr create -R acme/api -s f/y"))
        self.assertEqual(self.state("mr-create:acme/api:f/y"), "unconfirmed")

    def test_a_repeat_whose_mr_exists_is_refused_with_its_link(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "found"
        out = json.loads(self.run_gate(call).stdout)
        self.assertEqual(out["decision"], "deny")
        self.assertIn("https://git.example.com/acme/api/-/merge_requests/7", out["reason"])
        self.assertEqual(self.state("mr-create:acme/api:f/y"), "done")
        self.assertEqual(self.cli_log.read_text(encoding="utf-8").split(),
                         "mr list --source-branch f/y --all --output json -R acme/api".split())

    def test_a_repeat_whose_mr_is_missing_goes_to_the_gate_and_is_recorded_again(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        out = json.loads(self.run_gate(call).stdout)
        self.assertEqual(out["decision"], "force_ask")
        self.assertNotIn("not confirmed", out["reason"])
        self.ran(call)
        self.assertEqual(self.state("mr-create:acme/api:f/y"), "unconfirmed")

    def test_a_failed_check_asks_the_owner(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        self.mode = "fail"
        out = json.loads(self.run_gate(call).stdout)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not confirmed", out["reason"])
        self.assertIn("no such host", out["reason"])

    def test_a_missing_cli_asks_the_owner(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.ran(call)
        out = json.loads(self.run_gate(call, path=str(self.tmp / "empty")).stdout)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not confirmed", out["reason"])

    def test_gh_checks_the_pull_request_of_the_head_branch_in_the_given_repo(self):
        call = self.command("gh -R acme/api pr create --head f/q --fill")
        self.ran(call)
        self.mode = "found"
        out = json.loads(self.run_gate(call).stdout)
        self.assertEqual(out["decision"], "deny")
        self.assertIn("https://github.com/acme/api/pull/7", out["reason"])
        self.assertEqual(self.cli_log.read_text(encoding="utf-8").split(),
                         "pr list --head f/q --state all --json url,state -R acme/api".split())

    def test_a_repeated_comment_asks_the_owner_with_the_receipt(self):
        call = self.command("glab mr note 12 -R acme/api -m 'LGTM'")
        self.ran(call)
        out = json.loads(self.run_gate(call).stdout)
        self.assertEqual(out["decision"], "force_ask")
        self.assertIn("not confirmed", out["reason"])
        self.assertFalse(self.cli_log.exists())

    def test_a_call_with_an_error_still_fails(self):
        call = self.command("glab mr create -R acme/api -s f/y")
        self.run_gate({**call, "hookEventName": "PostToolUse", "error": "user denied"}, "--post")
        self.assertEqual(self.state("mr-create:acme/api:f/y"), "failed")

    def test_the_gate_hook_outlasts_the_check(self):
        from asf_hub import acp
        root = acp.write_gate(None, self.tmp / "g")
        hooks = json.loads((root / ".agents" / "hooks.json").read_text(encoding="utf-8"))[acp.GATE_HOOK]
        self.assertGreater(hooks["PreToolUse"][0]["hooks"][0]["timeout"], effects.CHECK_TIMEOUT + 2)


class UnconfirmedInClaudeTest(LifecycleTest):
    def test_claude_treats_an_unconfirmed_receipt_as_outcome_unknown(self):
        effects.record(self.hub, self.eff, "w-agy", True, "", confirmed=False)
        self.assertEqual(effects.begin(self.hub, self.eff, "w1")["decision"], "unknown")


class CliTest(unittest.TestCase):
    def test_effects_list_and_resolve(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ASF_HUB_DIR": tmp}):
            h = Hub()
            eff = effects.classify("mcp__gl__create_merge_request", {"project_id": "p", "source_branch": "b"})
            effects.begin(h, eff, "w1")
            h.close()
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(["effects"]), 0)
            self.assertIn("mr-create:p:b", out.getvalue())
            self.assertIn("outcome unknown", out.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["effect", "resolve", "mr-create:p:b", "done", "--result", "https://x/1",
                                           "--as", "owner"]), 0)
            out = io.StringIO()
            with redirect_stdout(out):
                cli.main(["effects"])
            self.assertIn("done", out.getvalue())
            self.assertIn("https://x/1", out.getvalue())

    def test_gate_tool_words_are_shared(self):
        self.assertEqual(gate.tool_words("createMergeRequest"), "create merge request")


if __name__ == "__main__":
    unittest.main()
