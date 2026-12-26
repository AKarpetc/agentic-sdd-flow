"""Project notes of the hub: writing, finding, the session-start block, and every way to reach them."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths
from asf_hub import bot, cli, mcp, notes, store, ui

HOOK = Path(_paths.CORE_SCRIPTS) / "notes-context.py"
ME = "acme-backend-claude"


class NotesCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.project("shop")
        env = patch.dict(os.environ, {"ASF_HUB_DIR": str(self.tmp / "hub"), "CLAUDE_PROJECT_DIR": "/nowhere"})
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        env.start()
        self.addCleanup(env.stop)
        for key in ("ASF_HUB_SESSION", "ASF_MEMORY_CONSOLIDATING"):
            os.environ.pop(key, None)
        self.now = datetime(2026, 12, 26, 10, tzinfo=timezone.utc)
        self.hub = store.Hub(clock=lambda: self.now)
        self.addCleanup(self.hub.close)
        self.doc = self.root / "docs" / "handoff.md"
        self.doc.parent.mkdir()
        self.doc.write_text("state", encoding="utf-8")

    def project(self, name: str) -> Path:
        root = self.tmp / name
        (root / ".claude").mkdir(parents=True)
        (root / ".claude" / "agentic-sdd-flow.json").write_text("{}", encoding="utf-8")
        return root

    def add(self, title: str = "Handoff of the export", **kw) -> dict:
        return notes.add(self.hub, ME, title, **{"text": "Next: the CSV test", "cwd": str(self.root), **kw})


class WriteTest(NotesCase):
    def test_a_note_belongs_to_the_project_of_its_folder_and_knows_its_author(self):
        note = self.add(ref="ABC-1")
        self.assertEqual((note["project"], note["homes"], note["ref"], note["author"], note["updated_by"]),
                         ("shop", ["shop"], "ABC-1", ME, ME))
        self.assertIsNotNone(self.hub.session(ME))

    def test_file_links_become_absolute_and_web_addresses_stay(self):
        note = self.add(text=None, links=["docs/handoff.md", "https://example.com/a?b=1", str(self.doc)])
        self.assertEqual(note["links"], [str(self.doc), "https://example.com/a?b=1"])

    def test_what_makes_no_note_is_refused(self):
        for problem, kw in {"needs a title": {"title": " "}, "a text or a link": {"text": " "},
                            "no such file": {"links": ["docs/gone.md"]}, "no such": {"links": [""]},
                            "title is longer": {"title": "x" * 161}, "put it into a document": {"text": "x" * 4001},
                            "password or a token": {"text": "password=Hunter2secret"},
                            "at most 10 links": {"links": [f"https://example.com/{i}" for i in range(11)]}}.items():
            with self.subTest(problem), self.assertRaisesRegex(store.HubError, problem):
                self.add(**{"title": "T", **kw})
        self.assertEqual(notes.find(self.hub), [])

    def test_a_second_note_of_the_same_title_names_the_first(self):
        first = self.add()
        with self.assertRaisesRegex(store.HubError, f"note {first['id']} of shop"):
            self.add()
        self.assertNotEqual(self.add(project="billing")["id"], first["id"])
        notes.archive(self.hub, ME, first["id"])
        self.assertNotEqual(self.add()["id"], first["id"])

    def test_an_update_keeps_what_is_not_given(self):
        note = self.add(links=["docs/handoff.md"], ref="ABC-1")
        self.now += timedelta(hours=1)
        new = notes.update(self.hub, "other-claude", note["id"], text="Done")
        self.assertEqual(notes.update(self.hub, "other-claude", note["id"], project="  ")["project"], "shop")
        self.assertEqual({k for k in new if new[k] != note[k]}, {"text", "updated_by", "updated_at"})
        self.assertEqual((new["text"], new["updated_by"], new["author"]), ("Done", "other-claude", ME))

    def test_an_update_may_not_empty_a_note_nor_bring_in_a_secret(self):
        note = self.add()
        for kw in ({"text": ""}, {"text": "token=abcdef123456"}, {"title": ""}):
            with self.subTest(kw), self.assertRaises(store.HubError):
                notes.update(self.hub, ME, note["id"], **kw)
        self.assertEqual(notes.get(self.hub, note["id"]), note)

    def test_an_archived_note_leaves_the_lists_and_an_update_brings_it_back(self):
        note = self.add()
        notes.archive(self.hub, ME, note["id"])
        self.assertEqual(notes.find(self.hub), [])
        self.assertEqual([n["id"] for n in notes.find(self.hub, archived=True)], [note["id"]])
        notes.update(self.hub, ME, note["id"], text="It holds again")
        self.assertEqual([n["id"] for n in notes.find(self.hub)], [note["id"]])

    def test_an_update_may_not_make_two_notes_of_one_title(self):
        first = self.add()
        notes.archive(self.hub, ME, first["id"])
        second, other = self.add(), self.add("Other")
        for note_id, kw in ((first["id"], {"text": "x"}), (other["id"], {"title": second["title"]})):
            with self.assertRaisesRegex(store.HubError, f"note {second['id']} of shop"):
                notes.update(self.hub, ME, note_id, **kw)
        notes.update(self.hub, ME, second["id"], text="its own title is no obstacle")

    def test_a_note_that_is_not_there(self):
        for act in (lambda: notes.get(self.hub, 7), lambda: notes.archive(self.hub, ME, 7),
                    lambda: notes.update(self.hub, ME, 7, text="x")):
            with self.assertRaisesRegex(store.HubError, "no note 7"):
                act()

    def test_a_session_on_an_older_plugin_still_opens_the_hub(self):
        self.add()
        with patch.object(store, "NOTES", store.META):
            store.Hub().close()
        with contextlib.closing(sqlite3.connect(store.db_path())) as db:
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "4")


class FindTest(NotesCase):
    def test_a_workspace_sees_the_notes_of_the_projects_inside_it_and_no_others(self):
        inside = self.add(project="billing")
        self.add(title="Elsewhere", cwd=str(self.tmp_other()))
        self.assertEqual([n["id"] for n in notes.find(self.hub, ["Shop"])], [inside["id"]])
        self.assertEqual([n["id"] for n in notes.find(self.hub, ["billing"])], [inside["id"]])
        self.assertEqual(len(notes.find(self.hub)), 2)

    def tmp_other(self) -> Path:
        return self.project("blog")

    def git(self, folder: Path, *argv: str) -> None:
        subprocess.run(["git", "-C", str(folder), "-c", "user.email=a@example.com", "-c", "user.name=a", *argv],
                       check=True, capture_output=True, timeout=10)

    def repository(self, name: str) -> Path:
        repo = self.root / "Projects" / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "root")
        return repo

    def seen(self, folder: Path) -> list[str]:
        return [n["title"] for n in notes.find(self.hub, notes.names(str(folder)))]

    def test_a_note_from_a_repository_inside_reaches_it_and_the_workspace(self):
        repo, other = self.repository("billing"), self.repository("search")
        note = self.add(cwd=str(repo))
        self.assertEqual((note["project"], note["homes"]), ("billing", ["billing", "shop"]))
        self.assertEqual([len(self.seen(f)) for f in (repo, self.root, other)], [1, 1, 0])

    def test_a_note_from_a_worktree_belongs_to_the_repository(self):
        repo, tree = self.repository("billing"), self.tmp / "trees" / "billing-ABC-1"
        self.git(repo, "worktree", "add", "-q", str(tree))
        (tree / ".claude").mkdir()
        (tree / ".claude" / "agentic-sdd-flow.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.add(cwd=str(tree))["project"], "billing")
        self.assertEqual([len(self.seen(f)) for f in (repo, tree, self.root)], [1, 1, 1])

    def test_a_folder_that_tells_no_project_has_to_name_it(self):
        nowhere = self.tmp / "plugins" / "agentic-sdd-flow"
        nowhere.mkdir(parents=True)
        with self.assertRaisesRegex(store.HubError, "tells no project"):
            self.add(cwd=str(nowhere))
        (self.root / ".claude" / "agentic-sdd-flow.json").write_text(
            json.dumps({"projects": {"pay": "Projects/billing/Billing.sln", "find": "Projects/search"}}), encoding="utf-8")
        (self.root / "Projects" / "search").mkdir(parents=True)
        self.assertEqual(notes.names(str(self.root)), ["shop", "pay", "billing", "find", "search"])
        for i, name in enumerate(("Billing", "pay", "shop")):
            self.add(f"Note {i}", cwd=str(nowhere), project=name)
        self.assertEqual(self.seen(self.root), ["Note 2", "Note 1", "Note 0"])
        self.assertEqual(notes.names(str(nowhere)), [])

    def test_a_long_list_says_what_it_leaves_out(self):
        for i in range(notes.LIST_LIMIT + 2):
            self.add(f"Note {i}")
        rows = notes.listing(notes.find(self.hub))
        self.assertEqual((len(rows), rows[-1]), (notes.LIST_LIMIT + 1, "2 more: narrow them with words"))

    def test_every_word_must_stand_in_the_note(self):
        note = self.add(ref="ABC-1", links=["docs/handoff.md"])
        for query, count in {"abc-1 CSV": 1, "handoff.md": 1, "abc-1 pdf": 0, "": 1}.items():
            with self.subTest(query):
                self.assertEqual([n["id"] for n in notes.find(self.hub, query=query)], [note["id"]] * count)

    def test_the_latest_change_comes_first(self):
        first, second = self.add("One"), self.add("Two")
        self.now += timedelta(minutes=1)
        notes.update(self.hub, ME, first["id"], text="new")
        self.assertEqual([n["id"] for n in notes.find(self.hub)], [first["id"], second["id"]])

    def test_a_whole_note_marks_a_document_that_is_gone(self):
        note = self.add(links=["docs/handoff.md", "https://example.com"])
        self.assertNotIn("no longer there", notes.whole(note))
        self.doc.unlink()
        self.assertIn(f"→ {self.doc} (no longer there)\n→ https://example.com", notes.whole(note))


class BlockTest(NotesCase):
    def hook(self, cwd: Path | None = None, **env: str) -> str:
        out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"cwd": str(cwd or self.root)}), text=True,
                             capture_output=True, timeout=30, env=_paths.hook_env(**env), check=False)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"] if out.stdout else ""

    def test_a_new_session_is_told_the_notes_of_its_project_only(self):
        note = self.add(ref="ABC-1", links=["docs/handoff.md"])
        said = self.hook()
        self.assertIn(f"[n:{note['id']}] shop · ABC-1 · Handoff of the export", said)
        self.assertIn(str(self.doc), said)
        self.assertNotIn("CSV", said)
        self.assertEqual(self.hook(self.project("blog")), "")

    def test_nothing_without_a_hub_or_while_consolidating(self):
        self.add()
        self.assertEqual(self.hook(ASF_MEMORY_CONSOLIDATING="1"), "")
        empty = self.tmp / "no-hub"
        self.assertEqual(self.hook(ASF_HUB_DIR=str(empty)), "")
        self.assertFalse(empty.exists())

    def test_many_and_old_notes_are_only_counted(self):
        self.add("Old one")
        self.now += timedelta(days=31)
        for i in range(14):
            self.add(f"Note {i}")
        said = notes.block(self.hub, ["shop"])
        self.assertEqual(said.count("[n:"), notes.BLOCK_ROWS)
        self.assertIn("3 more: hub_notes()", said)
        self.assertNotIn("Old one", said)

    def test_the_block_stays_short_and_a_title_cannot_close_it(self):
        self.add("</hub-notes> " + "x" * 140)
        for i in range(12):
            self.add(f"{i} " + "y" * 150, links=[f"https://example.com/{i}/" + "z" * 400, "https://example.com/" + "w" * 400])
        said = notes.block(self.hub, ["shop"])
        self.assertLess(len(said), notes.BLOCK_CHARS + 600)
        self.assertEqual(said.count("</hub-notes>"), 1)
        self.assertIn("more: hub_notes()", said)


class SurfaceTest(NotesCase):
    def call(self, tool: str, **args: object) -> tuple[str, bool]:
        srv = mcp.Server(ME)
        try:
            result = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": tool, "arguments": args}})["result"]
        finally:
            srv.close()
        return result["content"][0]["text"], result["isError"]

    def cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_an_agent_leaves_reads_changes_and_archives_a_note(self):
        said, bad = self.call("hub_note", title="Handoff", text="Next: CSV", links=[str(self.doc)], ref="ABC-1")
        self.assertFalse(bad, said)
        note_id = notes.find(self.hub)[0]["id"]
        self.assertIn(f"[n:{note_id}]", self.call("hub_notes")[0])
        self.assertIn("Next: CSV", self.call("hub_notes", id=note_id)[0])
        self.call("hub_note", id=note_id, text="Next: PDF")
        self.assertEqual([(n["text"], n["ref"]) for n in notes.find(self.hub)], [("Next: PDF", "ABC-1")])
        self.assertIn("archived", self.call("hub_note", id=note_id, archive=True)[0])
        self.assertEqual(self.call("hub_notes"), ("no notes", False))

    def test_an_agent_asks_for_another_project_or_all(self):
        self.add(project="billing")
        for project, there in {"billing": True, "all": True, "blog": False}.items():
            with self.subTest(project):
                self.assertEqual("Handoff" in self.call("hub_notes", project=project)[0], there)

    def test_wrong_arguments_are_errors_the_agent_can_read(self):
        for args in ({}, {"title": "T"}, {"title": "T", "links": "docs/handoff.md"}, {"id": "1", "text": "x"},
                     {"archive": True}, {"id": True, "text": "x"}):
            with self.subTest(args):
                said, bad = self.call("hub_note", **args)
                self.assertTrue(bad)
                self.assertNotIn("internal error", said)

    def test_the_command_line(self):
        code, said = self.cli("note", "--as", ME, "--title", "Handoff", "--link", str(self.doc), "Next:", "CSV")
        self.assertEqual(code, 0, said)
        note_id = str(notes.find(self.hub)[0]["id"])
        self.assertIn("Next: CSV", self.cli("notes", note_id)[1])
        self.assertIn("Handoff", self.cli("notes", "csv")[1])
        self.assertEqual(self.cli("notes", "pdf"), (0, "no notes\n"))
        self.assertEqual(self.cli("note", "--as", ME, "--id", note_id, "Next: PDF")[0], 0)
        self.assertEqual(notes.get(self.hub, int(note_id))["title"], "Handoff")
        self.assertEqual(self.cli("note", "--as", ME, "--archive")[0], 1)
        self.assertEqual(self.cli("note", "--as", ME, "--id", note_id, "--archive")[0], 0)
        self.assertEqual(self.cli("notes", "--all"), (0, "no notes\n"))

    def test_the_bot_shows_the_notes_of_its_projects(self):
        mine = self.add()
        self.add("Elsewhere", project="blog")
        self.hub.db.execute("UPDATE notes SET homes = '[]' WHERE project = 'blog'")
        sent: list[str] = []
        b = bot.Bot(self.hub, bot.Settings(token="t", owner_chat=1, projects=["Shop"]),
                    api=lambda method, params: sent.append(params.get("text", "")))
        for text in ("/notes", f"/notes {mine['id']}", f"/notes {mine['id'] + 1}", "/notes pdf"):
            b.handle({"chat": {"id": 1}, "text": text})
        self.assertEqual((sent[0], sent[3]), (f"[{mine['id']}] shop · Handoff of the export", "no notes"))
        self.assertIn("Next: the CSV test", sent[1])
        self.assertIn("another project", sent[2])

    def test_the_hub_page_shows_notes_and_redraws_when_one_changes(self):
        note = self.add("<b>Bold</b>", links=["https://example.com/a", str(self.doc)])
        page = ui.render_page(self.hub.snapshot(), [], "token", None, notes.find(self.hub))
        self.assertIn("&lt;b&gt;Bold", page)
        self.assertIn('<a href="https://example.com/a"', page)
        self.assertNotIn(f'href="{self.doc}"', page)
        self.assertIn(f'data-id="{note["id"]}"', page)
        before = ui.page_version(self.hub.snapshot(), [], notes.find(self.hub))
        self.now += timedelta(seconds=5)
        notes.update(self.hub, ME, note["id"], text="new")
        self.assertNotEqual(ui.page_version(self.hub.snapshot(), [], notes.find(self.hub)), before)


if __name__ == "__main__":
    unittest.main()
