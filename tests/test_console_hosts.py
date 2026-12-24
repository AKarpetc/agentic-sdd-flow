"""asf-console: finding the core plugin and reading hosts.json."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths

from asf_console import ConsoleError, core, hosts

ROOT = Path(_paths.REPO_ROOT)


def make_core(root: Path, version: str) -> Path:
    (root / "scripts" / "asf_hub").mkdir(parents=True)
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": core.CORE, "version": version}))
    return root


class CoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.addCleanup(setattr, sys, "path", list(sys.path))

    def test_the_core_next_to_the_plugin_in_a_marketplace_checkout(self):
        want = make_core(self.dir / "plugins" / core.CORE, "0.14.0")
        self.assertEqual(core.find(self.dir / "plugins" / "asf-console"), want)

    def test_the_newest_core_of_the_plugin_cache(self):
        for version in ("0.9.9", "0.14.9", "0.14.10"):
            make_core(self.dir / core.CORE / version, version)
        (self.dir / core.CORE / "tmp").mkdir()
        self.assertEqual(core.find(self.dir / "asf-console" / "0.1.0"), self.dir / core.CORE / "0.14.10")

    def test_no_core_says_what_to_install(self):
        with self.assertRaisesRegex(ConsoleError, "agentic-sdd-flow.*install"):
            core.find(self.dir / "asf-console" / "0.1.0")

    def test_an_old_core_is_refused_with_the_version_it_needs(self):
        make_core(self.dir / "plugins" / core.CORE, "0.12.4")
        with self.assertRaisesRegex(ConsoleError, r"0\.12\.4.*0\.14\.0"):
            core.load(self.dir / "plugins" / "asf-console")

    def test_loading_puts_the_core_first_on_the_import_path(self):
        root = make_core(self.dir / "plugins" / core.CORE, "0.14.0")
        self.assertEqual(core.load(self.dir / "plugins" / "asf-console"), "0.14.0")
        self.assertEqual(sys.path[0], str(root / "scripts"))

    def test_the_repository_ships_a_core_the_console_accepts(self):
        self.assertEqual(core.find(Path(_paths.CONSOLE_ROOT)), Path(_paths.CORE_ROOT))
        core.load(Path(_paths.CONSOLE_ROOT))


class HostsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ASF_CONSOLE_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(tmp.name) / "hosts.json"

    def write(self, value: object) -> None:
        self.path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def config(self, **extra: object) -> dict:
        return {"home": "mac", "hosts": {"mac": {"projects": {"acme-api": "~/src/acme-api"}}}, **extra}

    def test_without_the_file_there_is_this_machine_and_no_projects(self):
        config = hosts.load()
        self.assertEqual((config.home, config.port, len(config.hosts)), (hosts.DEFAULT_HOME, 8766, 1))
        self.assertEqual((config.local.name, config.local.projects), (hosts.DEFAULT_HOME, {}))

    def test_home_projects_are_expanded_and_other_machines_keep_their_paths(self):
        self.write({"home": "mac", "port": 9001, "hosts": {
            "pc": {"ssh": ["ssh", "user@pc"], "shell": "bash", "projects": {"acme-api": "~/acme"}, "tools": ["claude"]},
            "mac": {"projects": {"acme-api": "~/src/acme-api"}}}})
        config = hosts.load()
        self.assertEqual((config.port, config.local.projects), (9001, {"acme-api": Path.home() / "src" / "acme-api"}))
        pc = next(h for h in config.hosts if h.name == "pc")
        self.assertEqual((pc.ssh, pc.shell, pc.projects, pc.tools),
                         (("ssh", "user@pc"), "bash", {"acme-api": Path("~/acme")}, ("claude",)))

    def test_a_wrong_value_is_refused_by_its_field(self):
        mac = {"projects": {}}
        cases = {
            "hosts.json": "{",
            "home": {"hosts": {"mac": mac}},
            '"win"': {"home": "win", "hosts": {"mac": mac}},
            "hosts": {"home": "mac", "hosts": []},
            "port": self.config(port="80"),
            "port ": self.config(port=70000),
            '"origin"': {"home": "origin", "hosts": {"origin": mac}},
            '"my pc"': {"home": "mac", "hosts": {"mac": mac, "my pc": {"ssh": ["ssh", "x"]}}},
            "hosts.mac.projects": {"home": "mac", "hosts": {"mac": {"projects": ["a"]}}},
            "hosts.mac.projects.a": {"home": "mac", "hosts": {"mac": {"projects": {"a": 1}}}},
            "hosts.mac.ssh": {"home": "mac", "hosts": {"mac": {"ssh": ["ssh", "x"]}}},
            "hosts.pc.ssh": {"home": "mac", "hosts": {"mac": mac, "pc": {"projects": {}}}},
            "hosts.pc.tools": {"home": "mac", "hosts": {"mac": mac, "pc": {"ssh": ["ssh", "x"], "tools": ["antigravity"]}}},
            "hosts.mac.tools": {"home": "mac", "hosts": {"mac": {"tools": ["vim"]}}},
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                self.write(value)
                with self.assertRaises(ConsoleError) as caught:
                    hosts.load()
                self.assertIn(field.strip(), str(caught.exception))
                self.assertIn(str(self.path), str(caught.exception))

    def test_the_default_file_is_written_once_and_loads(self):
        self.assertEqual(hosts.write_default(), self.path)
        self.assertEqual(hosts.load().home, hosts.DEFAULT_HOME)
        self.write(self.config(port=9002))
        hosts.write_default()
        self.assertEqual(hosts.load().port, 9002)


class PluginTest(unittest.TestCase):
    def test_the_plugin_depends_on_the_core_and_is_in_the_marketplace(self):
        manifest = json.loads((Path(_paths.CONSOLE_ROOT) / ".claude-plugin" / "plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        entry = next(p for p in market["plugins"] if p["name"] == "asf-console")
        self.assertEqual((manifest["name"], manifest["dependencies"]), ("asf-console", ["agentic-sdd-flow"]))
        self.assertEqual((entry["version"], entry["source"]), (manifest["version"], "./plugins/asf-console"))
        self.assertTrue(os.access(Path(_paths.CONSOLE_ROOT) / "bin" / "asf-console", os.X_OK))


if __name__ == "__main__":
    unittest.main()
