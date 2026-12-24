"""asf-console: the page's texts and its pure rules, run in Node."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import _paths

PAGE = Path(_paths.CONSOLE_ROOT) / "page"
NODE = shutil.which("node")


def run_js(code: str) -> object:
    """The value printed by a module that sees the page's logic as `L` and its strings as `S`."""
    script = (f'import * as L from "{(PAGE / "logic.mjs").as_uri()}";\n'
              f'import {{ STRINGS as S }} from "{(PAGE / "strings.mjs").as_uri()}";\n'
              f"console.log(JSON.stringify((() => {{ {code} }})()));")
    out = subprocess.run([NODE or "node", "--input-type=module", "-e", script], capture_output=True, text=True,
                         timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class SourceTest(unittest.TestCase):
    def test_the_page_never_builds_html_from_text(self):
        for path in PAGE.glob("*.mjs"):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertNotRegex(text, r"innerHTML\s*=[^=]|outerHTML|insertAdjacentHTML|document\.write|\beval\(")

    def test_no_inline_script_or_style_that_the_policy_would_block(self):
        html = (PAGE / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)|<style|\son\w+=|\sstyle=")

    def test_every_text_key_the_page_uses_exists(self):
        keys = set(re.findall(r"^    (\w+):", (PAGE / "strings.mjs").read_text(encoding="utf-8"), re.MULTILINE))
        app = (PAGE / "app.mjs").read_text(encoding="utf-8")
        used = set(re.findall(r'\bt\("(\w+)"', app)) | set(re.findall(r'"((?:state|kind)[A-Z]\w+)"', app))
        self.assertGreater(len(used), 30)
        self.assertEqual(used - keys, set())


@unittest.skipUnless(NODE, "Node is not installed")
class LogicTest(unittest.TestCase):
    def test_both_languages_have_the_same_keys_and_placeholders(self):
        shape = run_js('const f = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => '
                       '[k, (v.match(/\\{\\w+\\}/g) ?? []).sort()])); return [f(S.en), f(S.ru)];')
        self.assertEqual(shape[0], shape[1])

    def test_the_language_follows_the_browser(self):
        self.assertEqual(run_js('return [["ru-RU", "en"], ["de", "ru"], ["de"], [], undefined, ["toString"]]'
                                ".map(L.pickLanguage);"), ["ru", "ru", "en", "en", "en", "en"])

    def test_ages(self):
        got = run_js('const t = L.translator("en"); const from = "2026-12-24T10:00:00+00:00"; '
                     'return ["2026-12-24T09:59:00Z", "2026-12-24T10:00:59Z", "2026-12-24T10:59:00Z", '
                     '"2026-12-25T11:00:00Z", "2026-12-27T10:00:00Z"].map((to) => L.age(from, to, t));')
        self.assertEqual(got, ["now", "now", "59 min", "25 h", "3 d"])

    def test_the_machine_line(self):
        got = run_js('const t = L.translator("en"); const clock = () => "14:05"; '
                     'return [L.hostFacts({online: true, live: 2, slots: 1, memory: 61}, t, clock), '
                     'L.hostFacts({online: true, live: 0, slots: 0, memory: null}, t, clock), '
                     'L.hostFacts({online: false, since: "x"}, t, clock)];')
        self.assertEqual(got, [["2 working", "room for 1 more", "memory 61%"], ["0 working", "room for 0 more"],
                               ["no connection since 14:05"]])

    def test_the_machine_filter(self):
        self.assertEqual(run_js('const w = [{host: "mac"}, {host: "pc"}]; '
                                'return [L.filterWorkers(w, "pc").length, L.filterWorkers(w, "").length];'), [1, 2])

    def test_steps_in_a_row_are_one_group_that_keeps_its_place(self):
        got = run_js('const e = ["task", "command", "read", "message", "edit"].map((kind) => ({kind})); '
                     "return L.groupEvents(e, 10).map((g) => [g.at, g.event?.kind ?? g.steps.length]);")
        self.assertEqual(got, [[10, "task"], [11, 2], [13, "message"], [14, 1]])

    def test_a_long_text_is_cut_at_a_word(self):
        self.assertIsNone(run_js('return L.shortened("x".repeat(700));'))
        cut = run_js('return L.shortened("word ".repeat(200));')
        self.assertTrue(cut.endswith("word…") and len(cut) <= 501, cut[-20:])
        self.assertEqual(len(run_js('return L.shortened("x".repeat(900));')), 501)

    def test_the_address_keeps_a_token_or_a_worker(self):
        self.assertEqual(run_js('return L.readHash("#token=ab%2Bc");')["token"], "ab+c")
        self.assertEqual(run_js('return L.readHash(L.writeHash({host: "mac", name: "a b&c"}));'),
                         {"token": None, "host": "mac", "worker": "a b&c"})


if __name__ == "__main__":
    unittest.main()
