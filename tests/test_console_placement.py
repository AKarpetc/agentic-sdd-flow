"""asf-console: which machines a project may run on, and finding its clone there."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401 - puts the plugins on the import path

from _console_net import Computer, git, origin
from asf_console import ConsoleError, cli, clones, fleet, hosts, launchd
from asf_console.hosts import Config, HostConfig
from asf_console.local import LocalHost
from asf_console.remote import RemoteHost
from asf_console.store import Store
from asf_hub.store import Hub, HubError

SSH = ["ssh", "x"]


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"ASF_CONSOLE_DIR": str(self.tmp / "console"), "ASF_HUB_DIR": str(self.tmp / "hub"),
                                      "ASF_HUB_RESOURCES": "off"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ASF_HUB_WORKER", None)
        self.addCleanup(setattr, sys, "path", list(sys.path))

    def write(self, **value: object) -> None:
        (self.tmp / "console").mkdir(exist_ok=True)
        (self.tmp / "console" / "hosts.json").write_text(json.dumps({"home": "mac", **value}))

    def read(self) -> dict:
        return json.loads((self.tmp / "console" / "hosts.json").read_text())

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class RuleTest(Case):
    def load(self, placement: object = None) -> Config:
        extra = {} if placement is None else {"placement": placement}
        self.write(hosts={"mac": {"projects": {"a": "/a", "b": "/b", "c": "/c"}},
                          "pc": {"ssh": SSH, "projects": {"b": "/far/b"}}, "pc2": {"ssh": SSH, "projects": {}}}, **extra)
        return hosts.load()

    def test_without_rules_a_project_runs_where_it_is_listed(self):
        config = self.load()
        self.assertEqual([config.machines_of(p) for p in "ab"], [("mac",), ("mac", "pc")])

    def test_one_project_on_some_machines_the_rest_by_the_star(self):
        config = self.load({"*": ["mac"], "a": ["pc", "pc2"], "b": "all"})
        self.assertEqual([config.machines_of(p) for p in "abc"], [("pc", "pc2"), ("mac", "pc", "pc2"), ("mac",)])

    def test_everything_everywhere(self):
        config = self.load({"*": "all"})
        self.assertEqual(config.machines_of("c"), ("mac", "pc", "pc2"))

    def test_without_a_star_the_others_keep_the_old_rule(self):
        self.assertEqual(self.load({"a": ["pc"]}).machines_of("b"), ("mac", "pc"))

    def test_a_wrong_rule_is_refused_by_its_name(self):
        for rule in ({"a": ["win"]}, {"a": []}, {"a": "pc"}, {"a": 1}, ["a"]):
            with self.subTest(rule=rule), self.assertRaisesRegex(ConsoleError, "placement"):
                self.load(rule)

    def test_a_machine_is_told_only_of_the_projects_that_may_run_there(self):
        far = {h.name: h for h in self.load({"*": ["mac"], "a": ["pc"]}).others}
        self.assertEqual((set(far["pc"].wanted), far["pc"].projects, far["pc2"].wanted), ({"a"}, {}, {}))


class CloneTest(Case):
    def test_one_address_in_every_spelling(self):
        for url in ("git@github.com:Acme/api.git", "https://github.com/acme/api", "https://bob:pw@github.com/acme/api.git/",
                    "ssh://git@github.com:22/acme/api.git"):
            with self.subTest(url=url):
                self.assertEqual(clones.address(url), "github.com/acme/api")

    def test_a_group_named_by_a_number_is_no_port(self):
        self.assertEqual(clones.address("git@git.acme.io:12345/api.git"), "git.acme.io/12345/api")
        self.assertEqual(clones.over_https("git@git.acme.io:12345/api.git"), "https://git.acme.io/12345/api.git")

    def test_clones_are_found_by_name_and_by_origin_worktrees_are_not(self):
        bare = origin(self.tmp)
        root = self.tmp / "src"
        git(self.tmp / "seed", "clone", "-q", str(bare), str(root / "group" / "shop"))
        git(root / "group" / "shop", "worktree", "add", "-q", "-b", "x", str(root / "group" / "shop-x"))
        self.assertEqual(clones.by_name((root,)), {"shop": root / "group" / "shop"})
        self.assertEqual(clones.by_origin((root,), {"api": clones.address(str(bare)), "no": "x/y"}),
                         {"api": [root / "group" / "shop"]})

    def test_credentials_stay_out_of_an_address(self):
        self.assertEqual(clones.public("https://bob:ghp_x@github.com/Acme/api.git"), "https://github.com/Acme/api.git")
        self.assertEqual(clones.public("https://bob:p@ss@github.com/a/b"), "https://github.com/a/b")
        self.assertEqual(clones.public("git@github.com:Acme/api.git"), "git@github.com:Acme/api.git")
        for url in ("git@github.com:Acme/api.git", "ssh://git@github.com:22/Acme/api.git"):
            self.assertEqual(clones.over_https(url), "https://github.com/Acme/api.git")

    def test_a_clone_under_two_roots_is_one_clone(self):
        repo = self.tmp / "src" / "w" / "solo"
        git(self.tmp, "init", "-q", str(repo))
        git(repo, "remote", "add", "origin", "https://x/y/solo")
        self.assertEqual(clones.by_origin((self.tmp / "src", self.tmp / "src" / "w"), {"p": "x/y/solo"}), {"p": [repo]})

    def test_two_clones_with_one_folder_name_are_left_to_the_explicit_list(self):
        for group in ("one", "two"):
            git(self.tmp, "init", "-q", str(self.tmp / "src" / group / "catalog"))
        self.assertEqual(clones.by_name((self.tmp / "src",)), {})


class TwoComputersTest(Case):
    def setUp(self):
        super().setUp()
        self.bare = origin(self.tmp)
        self.mac, self.pc = Computer(self.tmp, "mac", self.bare), Computer(self.tmp, "pc", self.bare)
        self.addCleanup(self.pc.kill_workers)
        self.addCleanup(self.mac.kill_workers)
        (self.pc.src / "acme-api").rename(self.pc.src / "other-name")
        self.entry = self.pc.config()

    def config(self, placement: dict, roots: bool = True) -> Config:
        self.write(placement=placement, hosts={
            "mac": {"roots": [str(self.mac.src)], "tools": ["claude"]},
            "pc": {"ssh": list(self.entry.ssh), "agent": self.entry.agent, "roots": [str(self.pc.src)] if roots else []}})
        return hosts.load()

    def build(self, config: Config) -> fleet.Fleet:
        made = fleet.build(config, Store(self.tmp / "console" / "console.db"), hub_factory=self.mac.hub)
        self.addCleanup(made.close)
        return made

    def test_a_project_found_there_by_its_origin_is_launched(self):
        got = self.build(self.config({"*": "all"})).dispatch("pc", "acme-api", "ABC-1", "Do it", "claude", by="orch")
        self.assertEqual(got, {"host": "pc", "name": "other-name-abc-1-claude-pc"})
        self.assertIn(str(self.pc.src / "other-name"), next(self.pc.src.rglob("brief.md")).read_text())

    def test_a_project_is_not_launched_where_it_may_not_run(self):
        made = self.build(self.config({"*": ["mac"]}))
        with self.assertRaisesRegex(HubError, "acme-api may run only on mac.*projects place"):
            made.dispatch("pc", "acme-api", "ABC-1", "Do it", "claude", by="orch")
        made = self.build(self.config({"acme-api": ["pc"]}))
        with self.assertRaisesRegex(HubError, "only on pc"):
            made.dispatch("mac", "acme-api", "ABC-1", "Do it", "claude", by="orch")
        self.assertEqual(made.state()["hosts"][0]["projects"], [])
        self.assertEqual(made.dispatch("auto", "acme-api", "ABC-1", "Do it", "claude", by="orch")["host"], "pc")

    def test_of_several_clones_the_one_named_like_the_project_is_taken_or_none(self):
        for name in ("_old", "zz"):
            git(self.tmp, "clone", "-q", str(self.bare), str(self.pc.src / name))
        remote = RemoteHost(next(h for h in self.config({"*": "all"}).others))
        self.addCleanup(remote.close)
        self.assertRegex(remote.check(project="acme-api", tool="claude", commit=None)["problem"],
                         "3 clones of acme-api.*_old.*hosts.pc.projects")
        (self.pc.src / "zz").rename(self.pc.src / "acme-api")
        again = RemoteHost(next(h for h in self.config({"*": "all"}).others))
        self.addCleanup(again.close)
        self.assertEqual(again.check(project="acme-api", tool="claude", commit=None)["repo"], str(self.pc.src / "acme-api"))

    def test_a_clone_that_breaks_off_leaves_nothing(self):
        host = LocalHost(HostConfig("pc", {}, wanted={"big": "x/y/big"}, roots=(self.tmp / "far",)), hub_factory=self.pc.hub,
                         runner=lambda argv, *a: (Path(argv[-1]).mkdir(), (124, "", "timed out"))[1])
        with self.assertRaisesRegex(HubError, "timed out"):
            host.clone(project="big", url="https://x/y/big.git")
        self.assertEqual(list((self.tmp / "far").iterdir()), [])

    def test_a_missing_clone_is_named_and_made(self):
        config = self.config({"*": "all"})
        git(self.mac.repo, "remote", "set-url", "origin", str(self.bare))
        for part in sorted((self.pc.src / "other-name").rglob("*"), reverse=True):
            part.rmdir() if part.is_dir() and not part.is_symlink() else part.unlink()
        (self.pc.src / "other-name").rmdir()
        remote = RemoteHost(next(h for h in config.others))
        self.addCleanup(remote.close)
        self.assertIn("asf-console projects clone acme-api --host pc", " ".join(remote.doctor()))
        code, out, err = self.main("projects", "clone", "acme-api", "--host", "pc")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue((self.pc.src / "origin" / "a.txt").is_file(), out)
        self.assertEqual(remote.check(project="acme-api", tool="claude", commit=None)["problem"], "")

    def test_the_table_and_a_change_of_the_rule(self):
        self.config({"*": ["mac"]})
        with patch.object(launchd, "restart", return_value=True) as restart:
            code, out, err = self.main("projects", "place", "acme-api", "mac", "pc")
        self.assertEqual((code, err, restart.call_count), (0, "", 1))
        self.assertEqual(self.read()["placement"], {"*": ["mac"], "acme-api": ["mac", "pc"]})
        self.assertIn("acme-api: mac, pc", self.main("projects")[1])
        with patch.object(launchd, "restart", return_value=False):
            self.assertIn("asf-console run", self.main("projects", "place", "*", "all")[2])
        self.assertEqual(self.read()["placement"]["*"], "all")

    def test_json_goes_after_the_command_and_stays_json(self):
        self.config({"*": ["mac"]})
        with patch.object(launchd, "restart", return_value=False):
            for argv in (("projects", "place", "acme-api", "mac", "--json"), ("projects", "--json", "place", "acme-api", "mac")):
                with self.subTest(argv=argv):
                    code, out, err = self.main(*argv)
                    self.assertEqual((code, json.loads(out)["acme-api"]), (0, ["mac"]))
                    self.assertIn("asf-console run", err)
        self.assertTrue(cli._parser().parse_args(["projects", "clone", "a", "--host", "pc", "--json"]).json)

    def test_this_machine_answers_only_for_projects_it_may_run(self):
        self.write(placement={"shop": ["pc"]}, hosts={
            "mac": {"projects": {"shop": "/nowhere/shop", "api": "/nowhere/api"}, "tools": ["claude"]},
            "pc": {"ssh": ["false"]}})
        found = " ".join(json.loads(self.main("hosts", "check", "--json")[1])["mac"])
        self.assertIn("/nowhere/api", found)
        self.assertNotIn("/nowhere/shop", found)

    def test_a_wrong_change_leaves_the_file_alone(self):
        self.config({"*": ["mac"]})
        before = self.read()
        for argv in (("nope", "pc"), ("acme-api", "win"), ("acme-api", "all", "pc")):
            with self.subTest(argv=argv), patch.object(launchd, "restart") as restart:
                self.assertEqual((self.main("projects", "place", *argv)[0], restart.called), (1, False))
        self.assertEqual(self.read(), before)


class HomeTest(Case):
    def test_one_clone_has_one_name(self):
        git(self.tmp, "init", "-q", str(self.tmp / "src" / "acme-api"))
        self.write(placement={"*": "all", "api": ["mac"]}, hosts={
            "mac": {"roots": [str(self.tmp / "src")], "projects": {"api": str(self.tmp / "src" / "acme-api")}},
            "pc": {"ssh": SSH, "roots": ["/x"]}})
        config = hosts.load()
        self.assertEqual((list(config.local.projects), config.others[0].wanted), (["api"], {}))

    def test_a_rule_for_nobody_is_pointed_out(self):
        self.write(placement={"*": "all", "acme-ap": ["mac"]}, hosts={"mac": {"projects": {"acme-api": "/a"}}})
        self.assertEqual(hosts.load().strangers, ("acme-ap",))
        self.assertIn("acme-ap: no such project", self.main("projects")[1])

    def test_a_project_of_another_machine_can_be_placed_back(self):
        self.write(hosts={"mac": {"projects": {"a": "/a"}}, "pc": {"ssh": SSH, "projects": {"only-pc": "/far"}}})
        with patch.object(launchd, "restart", return_value=True):
            self.assertEqual(self.main("projects", "place", "*", "mac")[0], 0)
            self.assertIn("only-pc: mac", self.main("projects")[1])
            self.assertEqual(self.main("projects", "place", "only-pc", "pc")[0], 0)
        self.assertEqual((hosts.load().strangers, hosts.load().others[0].projects), ((), {"only-pc": Path("/far")}))

    def test_a_first_rule_makes_the_file(self):
        with patch.object(launchd, "restart", return_value=True):
            self.assertEqual(self.main("projects", "place", "*", "all")[0], 0)
        self.assertEqual(self.read()["placement"], {"*": "all"})

    def test_this_machine_reads_its_roots_and_the_explicit_path_wins(self):
        for name in ("a", "b"):
            git(self.tmp, "init", "-q", str(self.tmp / "src" / name))
        self.write(hosts={"mac": {"roots": [str(self.tmp / "src")], "projects": {"b": "/mine/b"}}})
        self.assertEqual(hosts.load().local.projects, {"a": self.tmp / "src" / "a", "b": Path("/mine/b")})
        self.assertIsInstance(LocalHost(HostConfig("mac"), hub_factory=lambda: Hub(self.tmp / "h.db")), LocalHost)


if __name__ == "__main__":
    unittest.main()
