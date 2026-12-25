"""The Antigravity worker gate: agy asks before anything other people see, and stays silent otherwise."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import acp, effects, gate

SCRIPT = Path(_paths.CORE_SCRIPTS) / "agy-gate.py"


def command(line: str) -> dict:
    return {"hookEventName": "PreToolUse", "toolCall": {"id": "c1", "name": "run_command",
                                                        "args": {"CommandLine": line}}}


def mcp(server: str, tool: str) -> dict:
    return {"hookEventName": "PreToolUse", "toolCall": {"id": "c2", "name": "call_mcp_tool",
                                                        "args": {"ServerName": server, "ToolName": tool,
                                                                 "Arguments": {}}}}


class DecisionTest(unittest.TestCase):
    def test_push_is_force_asked_with_reason(self):
        got = gate.decision(command("cd repo && git push origin feature/x"), gate.DEFAULT_ASK)
        self.assertEqual(got["decision"], "force_ask")
        self.assertIn("git push", got["reason"])

    def test_merge_mr_create_deploy_and_publish_are_asked(self):
        for line in ("git merge main", "glab mr create --fill", "gh pr merge 5", "helm upgrade api ./chart",
                     "kubectl apply -f x.yaml", "werf converge", "npm publish", "dotnet nuget push a.nupkg"):
            with self.subTest(line=line):
                self.assertEqual(gate.decision(command(line), gate.DEFAULT_ASK)["decision"], "force_ask")

    def test_the_hub_is_not_asked_about_under_either_of_its_names(self):
        for server in ("asf-hub", "agentic-sdd-flow_asf-hub"):
            with self.subTest(server=server):
                call = mcp(server, "hub_post")
                call["toolCall"]["args"]["Arguments"] = {"ref": "/home/me/.agentic-sdd-flow/hub/report.md"}
                self.assertIsNone(gate.decision(call, gate.DEFAULT_ASK, ["/home/me/.agentic-sdd-flow/hub"]))
                self.assertIsNone(effects.classify_agy(call["toolCall"]))
        self.assertIsNotNone(gate.decision(mcp("other_asf-hub", "hub_post"), gate.DEFAULT_ASK))

    def test_git_options_before_push_are_still_asked(self):
        for line in ("git -C /w/repo push origin x", "git -c core.x=y push", "git --no-pager push",
                     "kubectl -n prod apply -f x.yaml", "helm --namespace api upgrade api ./chart",
                     "glab -R acme/api mr create"):
            with self.subTest(line=line):
                self.assertEqual(gate.decision(command(line), gate.DEFAULT_ASK)["decision"], "force_ask")

    def test_merge_base_and_merge_tree_are_not_asked(self):
        for line in ("git merge-base HEAD main", "git merge-tree a b", "git -C /w merge-base --is-ancestor a b"):
            with self.subTest(line=line):
                self.assertIsNone(gate.decision(command(line), gate.DEFAULT_ASK))

    def test_tools_named_after_a_read_verb_are_never_asked(self):
        for tool in ("get_merge_request", "list_merge_requests", "search_issues", "gitlab-get-mr-discussions"):
            with self.subTest(tool=tool):
                self.assertIsNone(gate.decision(mcp("gl", tool), gate.DEFAULT_ASK))

    def test_a_read_verb_first_does_not_hide_a_write_joined_after_it(self):
        for tool in ("get_and_delete_branch", "query_then_post", "listOrCreateIssue", "fetch-and-merge"):
            with self.subTest(tool=tool):
                self.assertEqual(gate.decision(mcp("x", tool), gate.DEFAULT_ASK)["decision"], "force_ask")

    def test_mcp_names_match_whole_words_only(self):
        for tool in ("postgres_query", "get_comments", "display", "credit_check", "list_deployments"):
            with self.subTest(tool=tool):
                self.assertIsNone(gate.decision(mcp("db", tool), gate.DEFAULT_ASK))
        for tool in ("create_issue", "postMessage", "sendMessage", "jira-transition-issue", "merge"):
            with self.subTest(tool=tool):
                self.assertEqual(gate.decision(mcp("x", tool), gate.DEFAULT_ASK)["decision"], "force_ask")

    def test_ordinary_command_gets_no_opinion(self):
        for line in ("git status", "git commit -m 'push the button'", "python3 -m unittest", "echo pushed"):
            with self.subTest(line=line):
                self.assertIsNone(gate.decision(command(line), gate.DEFAULT_ASK))

    def test_mcp_write_tool_is_force_asked(self):
        got = gate.decision(mcp("acme-tools", "gitlab-create-mr"), gate.DEFAULT_ASK)
        self.assertEqual(got["decision"], "force_ask")
        self.assertIn("acme-tools", got["reason"])
        self.assertIsNone(gate.decision(mcp("acme-tools", "gitlab-get-mr"), gate.DEFAULT_ASK))

    def test_the_workers_own_hub_is_never_asked(self):
        for tool in ("hub_post", "hub_set_status", "hub_claim", "hub_release"):
            with self.subTest(tool=tool):
                self.assertIsNone(gate.decision(mcp("asf-hub", tool), gate.DEFAULT_ASK))

    def test_other_tools_get_no_opinion(self):
        payload = {"toolCall": {"name": "write_file", "args": {"Path": "/w/delete_me.txt"}}}
        self.assertIsNone(gate.decision(payload, gate.DEFAULT_ASK))

    def test_config_patterns_replace_defaults_per_key(self):
        ask = gate.merge_ask({"commands": [r"\bmake\s+release\b"]})
        self.assertEqual(gate.decision(command("make release"), ask)["decision"], "force_ask")
        self.assertIsNone(gate.decision(command("git push"), ask))
        self.assertEqual(gate.decision(mcp("x", "post-message"), ask)["decision"], "force_ask")


class ScriptTest(unittest.TestCase):
    def run_gate(self, payload: object, env: dict, config: Path | None = None) -> subprocess.CompletedProcess:
        argv = [sys.executable, "-I", str(SCRIPT)] + (["--config", str(config)] if config else [])
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run(argv, input=data, capture_output=True, text=True, env=env, timeout=30)

    def test_push_is_force_asked_by_the_script(self):
        out = self.run_gate(command("git push"), dict(os.environ, ASF_HUB_SESSION="w1"))
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["decision"], "force_ask")

    def test_without_hub_session_env_output_is_empty(self):
        env = {k: v for k, v in os.environ.items() if k != "ASF_HUB_SESSION"}
        out = self.run_gate(command("git push"), env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_broken_input_gives_empty_output_and_exit_0(self):
        out = self.run_gate("not json", dict(os.environ, ASF_HUB_SESSION="w1"))
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_unreadable_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_gate(command("git push"), dict(os.environ, ASF_HUB_SESSION="w1"), Path(tmp) / "no.json")
        self.assertEqual(json.loads(out.stdout)["decision"], "force_ask")


class WriteGateTest(unittest.TestCase):
    def test_write_gate_writes_hooks_and_config_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ASF_HUB_DIR": str(Path(tmp) / "hub")}):
            root = acp.write_gate({"commands": [r"\bmake\s+release\b"]})
            self.assertEqual(root, Path(tmp) / "agy-gate")
            hooks = json.loads((root / ".agents" / "hooks.json").read_text(encoding="utf-8"))
            [group] = hooks["asf-worker-gate"]["PreToolUse"]
            self.assertEqual(group["matcher"], "*")
            self.assertIn(str(SCRIPT), group["hooks"][0]["command"])
            self.assertIn(str(acp.ask_path(root)), group["hooks"][0]["command"])
            ask = json.loads(acp.ask_path(root).read_text(encoding="utf-8"))
            self.assertEqual(ask["commands"], [r"\bmake\s+release\b"])
            self.assertEqual(ask["tools"], gate.DEFAULT_ASK["tools"])
            self.assertEqual(acp.write_gate({"commands": [r"\bmake\s+release\b"]}), root)
            self.assertEqual(sorted(p.name for p in root.iterdir()), [".agents"])

    def test_ensure_gate_rewrites_a_hook_pointing_at_a_missing_script_and_keeps_ask(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = acp.write_gate({"commands": [r"\bmake\s+release\b"]}, Path(tmp) / "g")
            hooks = root / ".agents" / "hooks.json"
            hooks.write_text(hooks.read_text(encoding="utf-8").replace(str(SCRIPT), "/old/version/agy-gate.py"),
                             encoding="utf-8")
            acp.ensure_gate(["agy", "acp", "--add-dir", str(root)])
            self.assertIn(str(SCRIPT), hooks.read_text(encoding="utf-8"))
            ask = json.loads(acp.ask_path(root).read_text(encoding="utf-8"))
            self.assertEqual(ask["commands"], [r"\bmake\s+release\b"])


if __name__ == "__main__":
    unittest.main()
