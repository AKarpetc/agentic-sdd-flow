"""Unit tests for shared/gate_baseline.py and scripts/sync-shared.py."""

import os
import subprocess
import sys
import tempfile
import unittest

import _paths

SHARED_HELPER = os.path.join(_paths.PLUGIN_ROOT, "shared", "gate_baseline.py")
SYNC_SCRIPT = os.path.join(_paths.SCRIPTS, "sync-shared.py")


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


if __name__ == "__main__":
    unittest.main()
