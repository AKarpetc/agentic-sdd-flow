"""Unit tests for shared/gate_baseline.py and scripts/sync-shared.py."""

import os
import subprocess
import sys
import tempfile
import unittest

import _paths

SHARED_HELPER = os.path.join(_paths.REPO_ROOT, "shared", "gate_baseline.py")
SYNC_SCRIPT = os.path.join(_paths.REPO_SCRIPTS, "sync-shared.py")


class GateBaselineTests(unittest.TestCase):
    def setUp(self):
        self.mod = _paths.load_module("gate_baseline", SHARED_HELPER)

    def test_filter_new_violations_only_returns_violations_above_baseline_count(self):
        before = [
            {"rule": "no-moq", "detail": "using Moq;"},
            {"rule": "no-moq", "detail": "new Mock<IFoo>()"},
        ]
        after = [
            {"rule": "no-moq", "detail": "using Moq;"},
            {"rule": "no-moq", "detail": "new Mock<IFoo>()"},
            {"rule": "no-moq", "detail": "new Mock<IBar>()"},
            {"rule": "no-ioptions", "detail": "IOptions<Cfg>"},
        ]
        new_ones = self.mod.filter_new_violations(before, after)
        self.assertEqual(len(new_ones), 2)
        self.assertEqual([v["rule"] for v in new_ones], ["no-moq", "no-ioptions"])

    def test_filter_new_violations_empty_when_no_increase(self):
        before = [{"rule": "r1"}, {"rule": "r1"}]
        after = [{"rule": "r1"}]
        self.assertEqual(self.mod.filter_new_violations(before, after), [])


class SyncSharedTests(unittest.TestCase):
    def _run(self, args):
        return subprocess.run(
            [sys.executable, SYNC_SCRIPT, *args],
            env=_paths.hook_env(),
            capture_output=True,
            text=True,
        )

    def test_sync_copies_shared_files_and_detects_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "shared")
            os.makedirs(src_dir)
            with open(os.path.join(src_dir, "gate_baseline.py"), "w", encoding="utf-8") as handle:
                handle.write("# v1\n")

            pack_dir = os.path.join(tmp, "packs", "asf-dotnet")
            os.makedirs(pack_dir)
            with open(os.path.join(pack_dir, "pack.json"), "w", encoding="utf-8") as handle:
                handle.write('{"name": "asf-dotnet"}\n')

            # Before sync, --check fails
            res_missing = self._run(["--shared-dir", src_dir, "--packs-dir", os.path.join(tmp, "packs"), "--check"])
            self.assertEqual(res_missing.returncode, 1)

            # Sync writes copy
            res_sync = self._run(["--shared-dir", src_dir, "--packs-dir", os.path.join(tmp, "packs")])
            self.assertEqual(res_sync.returncode, 0, res_sync.stderr)

            # After sync, --check passes
            res_ok = self._run(["--shared-dir", src_dir, "--packs-dir", os.path.join(tmp, "packs"), "--check"])
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)

            # Drift causes --check to fail
            target = os.path.join(pack_dir, "scripts", "gate_baseline.py")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("# drifted\n")
            res_drift = self._run(["--shared-dir", src_dir, "--packs-dir", os.path.join(tmp, "packs"), "--check"])
            self.assertEqual(res_drift.returncode, 1)
            self.assertIn("drift", res_drift.stdout.lower())

    def test_sync_also_reaches_the_core_plugin_without_pack_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "shared")
            os.makedirs(src_dir)
            with open(os.path.join(src_dir, "asf_config.py"), "w", encoding="utf-8") as handle:
                handle.write("# v1\n")
            core_manifest = os.path.join(tmp, "plugins", "core", ".claude-plugin")
            os.makedirs(core_manifest)
            with open(os.path.join(core_manifest, "plugin.json"), "w", encoding="utf-8") as handle:
                handle.write('{"name": "core"}\n')

            res = self._run(["--shared-dir", src_dir, "--packs-dir", os.path.join(tmp, "plugins")])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "plugins", "core", "scripts", "asf_config.py")))

    def test_pack_workflow_alias_is_the_core_workflow_with_the_pack_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared = os.path.join(tmp, "shared")
            os.makedirs(shared)
            core_wf = os.path.join(tmp, "plugins", "core", "workflows")
            os.makedirs(core_wf)
            os.makedirs(os.path.join(tmp, "plugins", "core", ".claude-plugin"))
            with open(os.path.join(tmp, "plugins", "core", ".claude-plugin", "plugin.json"), "w") as handle:
                handle.write('{"name": "core"}\n')
            with open(os.path.join(core_wf, "sdd.js"), "w") as handle:
                handle.write("export const meta = {\n  name: 'sdd',\n}\n// <pack-roles>\nconst PACK_ROLES = {}\nconst PACK_TEXT = {}\n// </pack-roles>\nbody()\n")
            pack = os.path.join(tmp, "plugins", "asf-x")
            os.makedirs(pack)
            with open(os.path.join(pack, "pack.json"), "w") as handle:
                handle.write('{"name": "asf-x", "workflow": "asf-x:x-sdd", "roles": {"implementer": "asf-x:impl"}, "workflowText": {"review": "Review per the x skill."}}\n')
            args = ["--shared-dir", shared, "--packs-dir", os.path.join(tmp, "plugins"), "--core-dir", os.path.join(tmp, "plugins", "core")]

            self.assertEqual(self._run(args + ["--check"]).returncode, 1)
            res = self._run(args)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(os.path.join(pack, "workflows", "x-sdd.js")) as handle:
                alias = handle.read()
            self.assertTrue(alias.startswith("export const meta = {\n  name: 'x-sdd',\n}"))
            self.assertIn('const PACK_ROLES = {\n  "implementer": "asf-x:impl"\n}', alias)
            self.assertIn('const PACK_TEXT = {\n  "review": "Review per the x skill."\n}', alias)
            self.assertTrue(alias.endswith("// </pack-roles>\nbody()\n"))
            self.assertEqual(self._run(args + ["--check"]).returncode, 0)

    def test_repository_copies_are_in_sync(self):
        res = self._run(["--check"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
