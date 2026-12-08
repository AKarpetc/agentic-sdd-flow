"""Unit tests for bin/resolve.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
