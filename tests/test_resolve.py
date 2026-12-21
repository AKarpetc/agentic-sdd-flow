"""Unit tests for bin/resolve.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import _paths

SCRIPT = os.path.join(_paths.CORE_BIN, "resolve.py")


class ResolveCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)
        self.mod = _paths.load_module("resolve_mod", SCRIPT)

    def _write(self, rel, content):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def _make_pack(self, name, detect, roles=None, commands=None, priority=None):
        manifest = {
            "name": name,
            "version": "0.1.0",
            "detect": detect,
            "roles": roles or {
                "implementer": f"{name}:impl",
                "reviewer": f"{name}:rev",
            },
            "commands": commands or {"test": "echo test"},
        }
        if priority is not None:
            manifest["priority"] = priority
        return self._write(f"packs/{name}/pack.json", json.dumps(manifest))

    def _run(self, args):
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            env=_paths.hook_env(),
            capture_output=True,
            text=True,
        )


class ResolveTests(ResolveCase):
    def test_parse_pack_tags(self):
        text = (
            'hello <asf-pack name="asf-dotnet" version="0.3.0" manifest="/p/dn/pack.json"/> '
            'and <asf-pack name="asf-python" version="0.1.0" manifest="/p/py/pack.json" />'
        )
        tags = self.mod.parse_pack_tags(text)
        self.assertEqual(len(tags), 2)
        self.assertEqual(tags[0]["name"], "asf-dotnet")
        self.assertEqual(tags[1]["manifest"], "/p/py/pack.json")

    def test_detects_pack_by_priority_dotnet_over_typescript(self):
        self._make_pack("asf-dotnet", ["*.sln", "*.csproj"])
        self._make_pack("asf-typescript", ["package.json"])
        proj = os.path.join(self.tmp, "proj")
        self._write("proj/App.sln", "")
        self._write("proj/package.json", "{}")

        res = self._run(["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs")])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["pack"]["name"], "asf-dotnet")
        self.assertEqual(data["roles"]["implementer"], "asf-dotnet:impl")
        self.assertEqual(data["workflowText"], {})

    def test_fallback_markers_count_only_when_no_pack_matches_its_own_markers(self):
        self._make_pack("asf-typescript", ["package.json"], priority=10)
        manifest = json.loads(open(self._make_pack("asf-python", ["pyproject.toml"], priority=20)).read())
        manifest["detectFallback"] = ["*.py"]
        self._write("packs/asf-python/pack.json", json.dumps(manifest))
        packs = os.path.join(self.tmp, "packs")
        self._write("web/package.json", "{}")
        self._write("web/build.py", "")
        self._write("loose/run.py", "")
        self._write("empty/README.md", "")
        pick = lambda rel: self._run(["--project-dir", os.path.join(self.tmp, rel), "--packs-dir", packs])
        self.assertEqual(json.loads(pick("web").stdout)["pack"]["name"], "asf-typescript")
        self.assertEqual(json.loads(pick("loose").stdout)["pack"]["name"], "asf-python")
        self.assertEqual(pick("empty").returncode, 2)

    def test_missing_pack_exits_2(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        proj = os.path.join(self.tmp, "empty_proj")
        os.makedirs(proj)

        res = self._run(["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs")])
        self.assertEqual(res.returncode, 2)
        self.assertIn("no language pack", res.stderr.lower())

    def test_equal_top_priority_tie_exits_2(self):
        self._make_pack("asf-rust", ["Cargo.toml"], priority=5)
        self._make_pack("asf-go", ["go.mod"], priority=5)
        proj = os.path.join(self.tmp, "poly")
        self._write("poly/Cargo.toml", "")
        self._write("poly/go.mod", "")

        res = self._run(["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs")])
        self.assertEqual(res.returncode, 2)
        self.assertIn("ambiguous", res.stderr.lower())

    def test_explicit_pack_overrides_detection_and_repo_roles_override_pack(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._make_pack("asf-python", ["pyproject.toml"])
        proj = os.path.join(self.tmp, "proj2")
        self._write("proj2/App.sln", "")
        self._write("proj2/.claude/agentic-sdd-flow.json", json.dumps({
            "extensions": {
                "roles": {"reviewer": "custom-reviewer"},
                "extraReviewers": ["sec-audit"],
            }
        }))

        res = self._run([
            "--project-dir", proj,
            "--packs-dir", os.path.join(self.tmp, "packs"),
            "--pack", "python",
        ])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["pack"]["name"], "asf-python")
        self.assertEqual(data["roles"]["reviewer"], "custom-reviewer")
        self.assertEqual(data["roles"]["implementer"], "asf-python:impl")
        self.assertEqual(data["extensions"]["extraReviewers"], ["sec-audit"])

    def test_gap_tests_comes_from_the_repo_then_the_pack_then_the_tests_role(self):
        self._make_pack("asf-dotnet", ["*.sln"], roles={"implementer": "asf-dotnet:impl", "reviewer": "asf-dotnet:rev",
                                                        "tests": "asf-dotnet:tests"})
        self._make_pack("asf-python", ["pyproject.toml"], roles={"reviewer": "asf-python:rev",
                                                                 "gapTests": "asf-python:gap"})
        self._write("dn/App.sln", "")
        self._write("py/pyproject.toml", "")
        packs = os.path.join(self.tmp, "packs")

        dotnet = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "dn"), "--packs-dir", packs]).stdout)
        self.assertEqual(dotnet["roles"]["tests"], "asf-dotnet:tests")
        self.assertEqual(dotnet["roles"]["gapTests"], "asf-dotnet:tests")

        python = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "py"), "--packs-dir", packs]).stdout)
        self.assertEqual(python["roles"]["gapTests"], "asf-python:gap")
        self.assertNotIn("tests", python["roles"])
        self.assertEqual(python["roles"]["implementer"], "agentic-sdd-flow:implementer")

        self._write("py/.claude/agentic-sdd-flow.json", json.dumps({"extensions": {"roles": {"gapTests": "team-gap"}}}))
        repo = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "py"), "--packs-dir", packs]).stdout)
        self.assertEqual(repo["roles"]["gapTests"], "team-gap")

    def _dotnet_like_pack(self):
        return self._write("packs/asf-dotnet/pack.json", json.dumps({
            "name": "asf-dotnet", "version": "0.1.0", "detect": ["*.sln"],
            "roles": {"implementer": "asf-dotnet:impl", "reviewer": "asf-dotnet:rev", "tests": "asf-dotnet:tests"},
            "commands": {"coverageDiff": "cov {packRoot}", "mutationDiff": "mut {packRoot}"},
            "workflowText": {"review": "review it"},
            "testGlobs": ["**/*Tests/**"],
            "acTag": {"pattern": "AC\\((AC-\\d+)\\)"},
            "maxParallel": 2,
            "risk": {"migration": ["**/Migrations/**"]},
        }))

    def test_the_core_and_pack_roots_are_in_the_output(self):
        manifest = self._dotnet_like_pack()
        self._write("svc/App.sln", "")
        data = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "svc"),
                                     "--packs-dir", os.path.join(self.tmp, "packs")]).stdout)
        self.assertEqual(data["coreRoot"], _paths.CORE_ROOT)
        self.assertEqual(data["packRoot"], os.path.dirname(manifest))

    def test_workflow_args_carry_what_the_sdd_workflow_reads_from_the_pack(self):
        manifest = self._dotnet_like_pack()
        self._write("svc/App.sln", "")
        self._write("svc/.claude/agentic-sdd-flow.json", json.dumps({"extensions": {"extraReviewers": ["team-rev"]}}))
        data = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "svc"),
                                     "--packs-dir", os.path.join(self.tmp, "packs")]).stdout)
        wf = data["workflowArgs"]
        self.assertEqual(wf["coreRoot"], _paths.CORE_ROOT)
        self.assertEqual(wf["packRoot"], os.path.dirname(manifest))
        self.assertEqual(wf["roles"], data["roles"])
        self.assertEqual(wf["roles"]["gapTests"], "asf-dotnet:tests")
        self.assertEqual(wf["text"], {"review": "review it"})
        self.assertEqual(wf["commands"], {"coverageDiff": "cov {packRoot}", "mutationDiff": "mut {packRoot}"})
        self.assertEqual(wf["acTag"], "AC\\((AC-\\d+)\\)")
        self.assertEqual(wf["testGlobs"], ["**/*Tests/**"])
        self.assertEqual(wf["packMaxParallel"], 2)
        self.assertEqual(wf["risk"], {"migration": ["**/Migrations/**"]})
        self.assertEqual(wf["extensions"], {"extraReviewers": ["team-rev"]})
        self.assertNotIn("maxParallel", wf)
        self.assertNotIn("gateMinutes", wf)

    def test_workflow_args_take_parallelism_and_the_gate_budget_from_the_repository(self):
        self._dotnet_like_pack()
        self._write("svc/App.sln", "")
        self._write("svc/.claude/agentic-sdd-flow.json", json.dumps({
            "maxParallel": 1, "gateMinutes": 30, "routing": {"default": "quick", "maxAutoTier": "mix"}}))
        data = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "svc"),
                                     "--packs-dir", os.path.join(self.tmp, "packs")]).stdout)
        self.assertEqual(data["workflowArgs"]["maxParallel"], 1)
        self.assertEqual(data["workflowArgs"]["gateMinutes"], 30)
        self.assertNotIn("extensions", data["workflowArgs"])
        self.assertEqual(data["routing"], {"default": "quick", "maxAutoTier": "mix"})

    def test_a_pack_without_tracing_keys_leaves_them_out(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write("svc/App.sln", "")
        data = json.loads(self._run(["--project-dir", os.path.join(self.tmp, "svc"),
                                     "--packs-dir", os.path.join(self.tmp, "packs")]).stdout)
        for key in ("acTag", "testGlobs", "packMaxParallel", "risk"):
            self.assertNotIn(key, data["workflowArgs"])
        self.assertEqual(data["routing"], {})

    def test_the_config_schema_accepts_parallelism_and_the_gate_budget(self):
        with open(os.path.join(_paths.CORE_ROOT, "schemas", "agentic-sdd-flow.schema.json"), encoding="utf-8") as handle:
            props = json.load(handle)["properties"]
        self.assertEqual(props["maxParallel"]["type"], "integer")
        self.assertEqual(props["gateMinutes"]["type"], "number")

    def test_check_extensions_valid_and_typo_suggestion(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        proj = os.path.join(self.tmp, "proj3")
        self._write("proj3/App.sln", "")
        self._write("proj3/.claude/skills/deploy-preview/SKILL.md", "---\nname: deploy-preview\n---\n")
        self._write("proj3/.claude/rules/OVERLAY-CONTRACT.md", "# rules")
        self._write("proj3/.claude/agentic-sdd-flow.json", json.dumps({
            "extensions": {
                "onDone": ["deploy-preview"],
                "contracts": [".claude/rules/OVERLAY-CONTRACT.md"],
            }
        }))

        ok = self._run(["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])
        self.assertEqual(ok.returncode, 0, ok.stderr)

        self._write("proj3/.claude/agentic-sdd-flow.json", json.dumps({
            "extensions": {
                "onDone": ["deploy-prevew"],
            }
        }))
        bad = self._run(["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])
        self.assertEqual(bad.returncode, 2)
        self.assertIn("onDone", bad.stderr)
        self.assertIn("deploy-preview", bad.stderr)

    def test_config_comes_from_the_config_dir_while_the_pack_is_detected_in_a_nested_project(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write("ws/Projects/Svc/Svc.sln", "")
        self._write("ws/.claude/skills/env-testing/SKILL.md", "---\nname: env-testing\n---\n")
        self._write("ws/.claude/agentic-sdd-flow.json", json.dumps({"extensions": {"testing": "env-testing"}}))
        workspace = os.path.join(self.tmp, "ws")

        res = self._run(["--project-dir", os.path.join(workspace, "Projects", "Svc"), "--config-dir", workspace,
                         "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["pack"]["name"], "asf-dotnet")
        self.assertEqual(data["extensions"]["testing"], "env-testing")

    def test_config_dir_defaults_to_the_session_project_root(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write("ws2/Projects/Svc/Svc.sln", "")
        self._write("ws2/.claude/agentic-sdd-flow.json", json.dumps({"extensions": {"texts": "my-voice"}}))
        workspace = os.path.join(self.tmp, "ws2")
        res = subprocess.run([sys.executable, SCRIPT, "--project-dir", os.path.join(workspace, "Projects", "Svc"),
                              "--packs-dir", os.path.join(self.tmp, "packs")],
                             env=_paths.hook_env(CLAUDE_PROJECT_DIR=workspace), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["extensions"]["texts"], "my-voice")

    def test_check_verifies_handoff_targets_and_moves_the_legacy_key_with_a_warning(self):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write("proj4/App.sln", "")
        self._write("proj4/.claude/skills/deploy-preview/SKILL.md", "---\nname: deploy-preview\n---\n")
        proj = os.path.join(self.tmp, "proj4")
        args = ["--project-dir", proj, "--packs-dir", os.path.join(self.tmp, "packs"), "--check"]

        self._write("proj4/.claude/agentic-sdd-flow.json", json.dumps({
            "extensions": {"handoffs": {"review-environment": "deploy-prevew"}}}))
        bad = self._run(args)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("extensions.handoffs.review-environment", bad.stderr)
        self.assertIn("deploy-preview", bad.stderr)

        self._write("proj4/.claude/agentic-sdd-flow.json", json.dumps({
            "handoffs": {"review-environment": "deploy-preview"}}))
        legacy = self._run(args)
        self.assertEqual(legacy.returncode, 0, legacy.stderr)
        self.assertIn("deprecated", legacy.stderr)
        self.assertEqual(json.loads(legacy.stdout)["extensions"]["handoffs"], {"review-environment": "deploy-preview"})

        self._write("proj4/.claude/agentic-sdd-flow.json", json.dumps({
            "handoffs": {"review-environment": "deploy-prevew"}}))
        self.assertEqual(self._run(args).returncode, 2)

    def _check_contracts(self, name, contracts):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write(f"{name}/App.sln", "")
        self._write(f"{name}/docs/SQL-RULES.md", "# sql")
        self._write(f"{name}/.claude/agentic-sdd-flow.json", json.dumps({"extensions": {"contracts": contracts}}))
        return self._run(["--project-dir", os.path.join(self.tmp, name),
                          "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])

    def test_check_accepts_a_contract_scoped_to_path_globs(self):
        res = self._check_contracts("ct-ok", [{"path": "docs/SQL-RULES.md", "paths": ["**/*.sql"]}])
        self.assertEqual(res.returncode, 0, res.stderr)
        contracts = json.loads(res.stdout)["extensions"]["contracts"]
        self.assertEqual(contracts, [{"path": "docs/SQL-RULES.md", "paths": ["**/*.sql"]}])

    def test_check_rejects_paths_that_are_not_a_list_of_globs(self):
        for name, paths in (("ct-str", "**/*.sql"), ("ct-num", [3]), ("ct-empty", [])):
            with self.subTest(name):
                res = self._check_contracts(name, [{"path": "docs/SQL-RULES.md", "paths": paths}])
                self.assertEqual(res.returncode, 2)
                self.assertIn("extensions.contracts", res.stderr)
                self.assertIn("paths", res.stderr)

    def test_check_rejects_an_absolute_missing_or_absent_contract_path(self):
        absolute = os.path.join(self.tmp, "ct-abs", "docs", "SQL-RULES.md")
        for name, path, needle in (("ct-abs", absolute, "relative"), ("ct-miss", "docs/NOPE.md", "does not exist"),
                                   ("ct-none", None, "path")):
            with self.subTest(name):
                entry = {"paths": ["**/*.sql"]} if path is None else {"path": path, "paths": ["**/*.sql"]}
                res = self._check_contracts(name, [entry])
                self.assertEqual(res.returncode, 2)
                self.assertIn("extensions.contracts", res.stderr)
                self.assertIn(needle, res.stderr)

    def _check_orchestration(self, name, orchestration):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write(f"{name}/App.sln", "")
        self._write(f"{name}/.claude/agentic-sdd-flow.json", json.dumps({"orchestration": orchestration}))
        return self._run(["--project-dir", os.path.join(self.tmp, name),
                          "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])

    def test_check_accepts_a_valid_orchestration_block(self):
        res = self._check_orchestration("orch-ok", {
            "tools": {"claude": {"command": "claude", "model": "opus"}, "antigravity": {"model": None}},
            "worktreeRoot": None, "branchPattern": "feature/{key}", "lockKind": "ticket",
            "dir": "temp/plans/orchestrate", "trackSessions": True})
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_check_rejects_track_sessions_that_is_not_a_boolean(self):
        res = self._check_orchestration("orch-track", {"trackSessions": "yes"})
        self.assertEqual(res.returncode, 2)
        self.assertIn("orchestration.trackSessions", res.stderr)

    def _check_hosts(self, name, hosts):
        self._make_pack("asf-dotnet", ["*.sln"])
        self._write(f"{name}/App.sln", "")
        self._write(f"{name}/.claude/agentic-sdd-flow.json", json.dumps({"hosts": hosts}))
        return self._run(["--project-dir", os.path.join(self.tmp, name),
                          "--packs-dir", os.path.join(self.tmp, "packs"), "--check"])

    def test_check_accepts_a_valid_antigravity_block(self):
        res = self._check_hosts("hosts-ok", {"antigravity": {
            "dir": ".agents", "skills": {"paths": [".claude/skills"], "exclude": ["local-browser"]},
            "packRules": ["asf-dotnet"], "agents": {"plugin": "acme-skills", "source": ".claude/agents"}}})
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_check_rejects_unknown_hosts_and_wrong_types(self):
        res = self._check_hosts("hosts-bad", {"codex": {}, "antigravity": {
            "skils": {}, "packRules": "asf-dotnet", "agents": {"plugin": ""}}})
        self.assertEqual(res.returncode, 2)
        for text in ("hosts: unknown host 'codex'", "hosts.antigravity key 'skils'", "Did you mean 'skills'",
                     "hosts.antigravity.packRules", "hosts.antigravity.agents.plugin"):
            self.assertIn(text, res.stderr)

    def test_check_rejects_branch_pattern_without_key(self):
        res = self._check_orchestration("orch-branch", {"branchPattern": "feature/main"})
        self.assertEqual(res.returncode, 2)
        self.assertIn("orchestration.branchPattern", res.stderr)
        self.assertIn("{key}", res.stderr)

    def test_check_rejects_unknown_tool(self):
        res = self._check_orchestration("orch-tool", {"tools": {"codex": {"command": "codex"}}})
        self.assertEqual(res.returncode, 2)
        self.assertIn("orchestration.tools", res.stderr)
        self.assertIn("codex", res.stderr)

    def test_check_rejects_a_bad_command_an_absolute_dir_and_unknown_keys(self):
        res = self._check_orchestration("orch-misc", {
            "tools": {"claude": {"command": 7, "model": 3, "flags": "-x"}},
            "dir": os.path.join(self.tmp, "abs"), "worktreeRoot": 1, "lockKnd": "ticket"})
        self.assertEqual(res.returncode, 2)
        for needle in ("orchestration.tools.claude.command", "orchestration.tools.claude.model",
                       "orchestration.tools.claude key 'flags'", "orchestration.dir", "orchestration.worktreeRoot",
                       "'lockKnd'", "lockKind"):
            self.assertIn(needle, res.stderr)

    def test_check_rejects_an_orchestration_block_that_is_not_an_object(self):
        res = self._check_orchestration("orch-list", ["claude"])
        self.assertEqual(res.returncode, 2)
        self.assertIn("'orchestration' must be a JSON object", res.stderr)

    def test_check_unit_returns_no_errors_when_the_block_is_absent(self):
        self.assertEqual(self.mod.check_orchestration(None), [])


class ShippedPackDetection(ResolveCase):
    """Detection with the manifests this repository ships, not test doubles."""

    PACKS = os.path.join(_paths.REPO_ROOT, "plugins")

    def resolve(self, rel):
        res = self._run(["--project-dir", os.path.join(self.tmp, rel), "--packs-dir", self.PACKS])
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_a_typescript_project_resolves_to_the_typescript_pack(self):
        self._write("api/package.json", '{"type": "module"}')
        self._write("api/tsconfig.json", "{}")
        self._write("api/wrangler.jsonc", "{}")
        self._write("api/src/index.ts", "export default {};\n")
        data = self.resolve("api")
        self.assertEqual(data["pack"]["name"], "asf-typescript")
        self.assertEqual(data["roles"]["implementer"], "agentic-sdd-flow:implementer")
        self.assertEqual(data["roles"]["gapTests"], "asf-typescript:ts-tests-writer")
        self.assertEqual(data["commands"]["test"], "npm test")

    def test_a_javascript_only_forge_app_resolves_to_the_typescript_pack(self):
        self._write("app/package.json", '{"name": "app"}')
        self._write("app/manifest.yml", "modules: {}\n")
        self._write("app/src/index.js", "export const handler = () => 1;\n")
        self._write("app/static/ui/src/App.jsx", "export function App() { return null; }\n")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "app", "tsconfig.json")))
        self.assertEqual(self.resolve("app")["pack"]["name"], "asf-typescript")

    def test_dotnet_wins_a_mixed_repository_by_priority(self):
        self._write("mixed/App.sln", "")
        self._write("mixed/package.json", "{}")
        self._write("mixed/tsconfig.json", "{}")
        self.assertEqual(self.resolve("mixed")["pack"]["name"], "asf-dotnet")

    def test_the_typescript_pack_is_found_through_its_session_tag(self):
        self._write("web/package.json", "{}")
        tag = '<asf-pack name="asf-typescript" version="0.1.0" manifest="%s"/>' % os.path.join(
            self.PACKS, "asf-typescript", "pack.json")
        res = self._run(["--project-dir", os.path.join(self.tmp, "web"), "--pack-tag", tag])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["pack"]["name"], "asf-typescript")


    def test_a_pyproject_project_resolves_to_the_python_pack(self):
        self._write("svc/pyproject.toml", "[project]\nname = 'svc'\nrequires-python = '>=3.9'\n")
        self._write("svc/svc/__init__.py", "")
        data = self.resolve("svc")
        self.assertEqual(data["pack"]["name"], "asf-python")
        self.assertEqual(data["roles"]["reviewer"], "asf-python:py-reviewer")
        self.assertEqual(data["roles"]["gapTests"], "asf-python:py-tests-writer")
        self.assertIn("pyrun.py test", data["commands"]["test"])

    def test_a_requirements_only_project_resolves_to_the_python_pack(self):
        self._write("tool/requirements.txt", "requests>=2.31\n")
        self._write("tool/fetch.py", "import requests\n")
        self.assertEqual(self.resolve("tool")["pack"]["name"], "asf-python")

    def test_a_folder_of_python_scripts_resolves_to_the_python_pack_by_fallback(self):
        self._write("scripts/backup.py", "import shutil\n")
        self._write("scripts/rotate_logs.py", "import os\n")
        self.assertEqual(self.resolve("scripts")["pack"]["name"], "asf-python")

    def test_a_project_whose_package_sits_one_level_down_resolves_to_the_python_pack(self):
        self._write("tool/mytool/__init__.py", "")
        self._write("tool/mytool/cli.py", "def main():\n    return 0\n")
        self._write("tool/run", "#!/bin/sh\npython3 -m mytool\n")
        self.assertEqual(self.resolve("tool")["pack"]["name"], "asf-python")

    def test_a_nested_package_does_not_turn_a_typescript_project_into_python(self):
        self._write("web/package.json", "{}")
        self._write("web/tools/__init__.py", "")
        self.assertEqual(self.resolve("web")["pack"]["name"], "asf-typescript")

    def test_python_wins_over_typescript_by_priority(self):
        self._write("both/package.json", "{}")
        self._write("both/pyproject.toml", "[project]\nname = 'both'\n")
        self.assertEqual(self.resolve("both")["pack"]["name"], "asf-python")

    def test_a_stray_script_does_not_turn_a_typescript_project_into_python(self):
        self._write("web/package.json", "{}")
        self._write("web/tsconfig.json", "{}")
        self._write("web/gen_icons.py", "print('icons')\n")
        self.assertEqual(self.resolve("web")["pack"]["name"], "asf-typescript")

    def test_dotnet_still_wins_over_python(self):
        self._write("mixed/App.sln", "")
        self._write("mixed/pyproject.toml", "[project]\nname = 'tools'\n")
        self.assertEqual(self.resolve("mixed")["pack"]["name"], "asf-dotnet")

    def test_swift_wins_over_python_by_priority(self):
        self._write("both/Package.swift", "// swift-tools-version:5.9\n")
        self._write("both/pyproject.toml", "[project]\nname = 'tools'\n")
        self.assertEqual(self.resolve("both")["pack"]["name"], "asf-swift")


class SwiftPackDetection(ResolveCase):
    """asf-swift against the shipped manifests: XcodeGen apps, SwiftPM packages, mixed repositories."""

    PACKS = ShippedPackDetection.PACKS
    resolve = ShippedPackDetection.resolve

    def test_an_xcodegen_app_resolves_to_the_swift_pack(self):
        self._write("app/project.yml", "name: Notes\ntargets:\n  Notes:\n    type: application\n")
        self._write("app/Notes/NotesApp.swift", "import SwiftUI\n")
        data = self.resolve("app")
        self.assertEqual(data["pack"]["name"], "asf-swift")
        self.assertEqual(data["roles"]["implementer"], "agentic-sdd-flow:implementer")
        self.assertEqual(data["roles"]["reviewer"], "asf-swift:swift-reviewer")
        self.assertEqual(data["roles"]["gapTests"], "asf-swift:swift-tests-writer")
        self.assertIn("swift-cmd.sh test", data["commands"]["test"])

    def test_a_swiftpm_package_resolves_to_the_swift_pack(self):
        self._write("pkg/Package.swift", "// swift-tools-version:5.9\n")
        self._write("pkg/Sources/Core/Core.swift", "public struct Core {}\n")
        self.assertEqual(self.resolve("pkg")["pack"]["name"], "asf-swift")

    def test_swift_wins_over_typescript_in_a_repository_with_both(self):
        self._write("both/project.yml", "name: App\n")
        self._write("both/App.xcodeproj/project.pbxproj", "{}\n")
        self._write("both/package.json", "{}")
        self._write("both/tsconfig.json", "{}")
        self._write("both/web/src/index.ts", "export {};\n")
        self.assertEqual(self.resolve("both")["pack"]["name"], "asf-swift")

    def test_dotnet_still_wins_over_swift(self):
        self._write("mixed/App.sln", "")
        self._write("mixed/Package.swift", "// swift-tools-version:5.9\n")
        self.assertEqual(self.resolve("mixed")["pack"]["name"], "asf-dotnet")



class ActivePackMark(ResolveCase):
    """`--mark-active` names the run's packs in the active-pack mark; `--clear-active` removes it."""

    def setUp(self):
        super().setUp()
        self.active_pack = _paths.load_module("active_pack_mod", os.path.join(_paths.CORE_SCRIPTS, "active_pack.py"))
        self.project = os.path.join(self.tmp, "svc")
        self._write("svc/pyproject.toml", "[project]\nname = 'svc'\n")
        for name, detect, globs in (("asf-python", ["pyproject.toml"], ["**/*.py"]),
                                    ("asf-typescript", ["package.json"], ["**/*.ts", "**/*.tsx"]),
                                    ("asf-swift", ["Package.swift"], ["**/*.swift"])):
            manifest = {"name": name, "version": "0.1.0", "detect": detect, "sourceGlobs": globs,
                        "roles": {"implementer": f"{name}:impl", "reviewer": f"{name}:rev"}}
            self._write(f"packs/{name}/pack.json", json.dumps(manifest))

    def mark(self, *args):
        return subprocess.run(
            [sys.executable, SCRIPT, "--project-dir", self.project, "--packs-dir", os.path.join(self.tmp, "packs"),
             *args],
            env=_paths.hook_env(GIT_CEILING_DIRECTORIES=os.path.dirname(self.tmp)),
            capture_output=True, text=True, timeout=60)

    def mark_file(self):
        return os.path.join(self.project, ".superpowers", "sdd", "active-pack.json")

    def stored(self):
        with open(self.mark_file(), encoding="utf-8") as handle:
            return json.load(handle)

    def test_mark_active_writes_the_resolved_pack_and_the_task_files_and_prints_the_mark(self):
        res = self.mark("--mark-active", "PROJ-1-202612191000", "--mark-file", "svc/core.py",
                        "--mark-file", "tests/test_core.py")
        self.assertEqual(res.returncode, 0, res.stderr)
        printed = json.loads(res.stdout)
        self.assertEqual(printed, self.stored())
        self.assertEqual(printed["runId"], "PROJ-1-202612191000")
        self.assertEqual(printed["packs"], ["asf-python"])
        self.assertEqual(printed["files"], ["svc/core.py", "tests/test_core.py"])

    def test_a_task_spanning_two_packs_marks_both(self):
        res = self.mark("--mark-active", "PROJ-2-202612191000", "--mark-file", "svc/api.py",
                        "--mark-file", "web/src/client.ts")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.stored()["packs"], ["asf-python", "asf-typescript"])

    def test_a_fresh_mark_of_another_run_refuses_with_exit_3_and_keeps_the_mark(self):
        first = self.active_pack.write(self.project, "PROJ-1-202612191000", ["asf-python"], ["a.py"])
        res = self.mark("--mark-active", "PROJ-9-202612191100", "--mark-file", "b.py")
        self.assertEqual(res.returncode, 3)
        self.assertEqual(res.stdout, "")
        self.assertIn("another run PROJ-1-202612191000 is in progress in %s (started %s)"
                      % (self.project, first["startedAt"]), res.stderr)
        self.assertIn("to release it: python3 %s --project-dir %s --clear-active PROJ-1-202612191000"
                      % (SCRIPT, self.project), res.stderr)
        self.assertEqual(self.stored(), first)

    def test_the_same_run_refreshes_the_mark_and_keeps_its_start(self):
        earlier = datetime.now(timezone.utc) - timedelta(hours=1)
        first = self.active_pack.write(self.project, "PROJ-1-202612191000", ["asf-python"], ["a.py"], now=earlier)
        res = self.mark("--mark-active", "PROJ-1-202612191000", "--mark-file", "a.py", "--mark-file", "b.py")
        self.assertEqual(res.returncode, 0, res.stderr)
        mark = self.stored()
        self.assertEqual(mark["startedAt"], first["startedAt"])
        self.assertGreater(mark["updatedAt"], first["updatedAt"])
        self.assertEqual(mark["files"], ["a.py", "b.py"])

    def test_a_stale_mark_of_another_run_is_replaced(self):
        self.active_pack.write(self.project, "PROJ-1-202612190100", ["asf-python"], ["a.py"],
                               now=datetime.now(timezone.utc) - timedelta(hours=7))
        res = self.mark("--mark-active", "PROJ-2-202612191000")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.stored()["runId"], "PROJ-2-202612191000")

    def test_clear_active_removes_only_its_own_run_and_exits_0_without_a_mark(self):
        self.active_pack.write(self.project, "PROJ-1-202612191000", ["asf-python"], ["a.py"])
        other = self.mark("--clear-active", "PROJ-9-202612191100")
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertTrue(os.path.isfile(self.mark_file()))
        own = self.mark("--clear-active", "PROJ-1-202612191000")
        self.assertEqual(own.returncode, 0, own.stderr)
        self.assertFalse(os.path.exists(self.mark_file()))
        again = self.mark("--clear-active", "PROJ-1-202612191000")
        self.assertEqual(again.returncode, 0, again.stderr)

    def block_mark_dir(self):
        """A regular file where the mark's directory belongs, so creating or removing the mark fails."""
        self._write("svc/.superpowers", "")

    def test_an_unwritable_mark_exits_1_with_a_message_and_no_traceback(self):
        self.block_mark_dir()
        res = self.mark("--mark-active", "PROJ-1-202612191000", "--mark-file", "a.py")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stdout, "")
        self.assertIn("cannot write the active-pack mark in %s: " % self.project, res.stderr)
        self.assertNotIn("Traceback", res.stderr)

    def test_clear_active_with_a_file_in_place_of_the_mark_dir_exits_0_without_a_traceback(self):
        self.block_mark_dir()
        res = self.mark("--clear-active", "PROJ-1-202612191000")
        self.assertEqual(res.returncode, 0)
        self.assertNotIn("Traceback", res.stderr)

    def test_an_unremovable_mark_exits_0_with_a_message_and_no_traceback(self):
        self.active_pack.write(self.project, "PROJ-1-202612191000", ["asf-python"], ["a.py"])
        sdd = os.path.dirname(self.mark_file())
        os.chmod(sdd, 0o500)
        self.addCleanup(os.chmod, sdd, 0o700)
        res = self.mark("--clear-active", "PROJ-1-202612191000")
        self.assertEqual(res.returncode, 0)
        self.assertIn("cannot clear the active-pack mark in %s: " % self.project, res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue(os.path.isfile(self.mark_file()))


if __name__ == "__main__":
    unittest.main()
