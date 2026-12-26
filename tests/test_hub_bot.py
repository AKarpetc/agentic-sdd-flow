"""Hub bot: Telegram without a model — brief, notifications, guarded commands, the orchestrator launch."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import bot, orchestrator, permits
from asf_hub.store import Hub

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
OWNER_CHAT = 111


class Clock:
    def __init__(self, at: datetime = T0):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def tick(self, **kw) -> None:
        self.at += timedelta(**kw)


class FakeTelegram:
    """Answers getUpdates from a queue and records every other call."""

    def __init__(self):
        self.queue: list[dict] = []
        self.calls: list[tuple[str, dict]] = []
        self.next_id = 1
        self.failing: set[str] = set()

    def message(self, text: str, chat: int = OWNER_CHAT, message_id: int = 7) -> None:
        self.queue.append({"update_id": self.next_id,
                           "message": {"message_id": message_id, "chat": {"id": chat}, "text": text}})
        self.next_id += 1

    def press(self, data: str, chat: int = OWNER_CHAT, message_id: int = 99) -> None:
        self.queue.append({"update_id": self.next_id,
                           "callback_query": {"id": f"cb{self.next_id}", "from": {"id": chat}, "data": data,
                                              "message": {"message_id": message_id, "chat": {"id": chat}}}})
        self.next_id += 1

    def __call__(self, method: str, params: dict):
        if method == "getUpdates":
            out = [u for u in self.queue if u["update_id"] >= params.get("offset", 0)]
            self.queue = []
            return out
        self.calls.append((method, params))
        if method in self.failing:
            raise RuntimeError(f"{method}: Bad Request: query is too old")
        return {"message_id": 99}

    def sent(self) -> list[str]:
        return [p["text"] for m, p in self.calls if m == "sendMessage"]


class BotCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": str(self.home), "ASF_HUB_DIR": str(self.home / "hub")})
        env.start()
        self.addCleanup(env.stop)
        self.clock = Clock()
        self.hub = Hub(clock=self.clock)
        self.addCleanup(self.hub.close)
        self.tg = FakeTelegram()
        self.launched: list[str] = []
        self.bot = bot.Bot(self.hub, bot.Settings(token="t", owner_chat=OWNER_CHAT, password="s3cret"),
                           api=self.tg, launcher=lambda: self.launched.append("orch") or "orchestrator starting")

    def say(self, text: str, chat: int = OWNER_CHAT) -> list[str]:
        before = len(self.tg.sent())
        self.tg.message(text, chat)
        self.bot.poll_once(timeout=0)
        return self.tg.sent()[before:]


class CommandsTest(BotCase):
    def test_status_answers_with_the_hub_brief(self):
        self.hub.join("w1", "claude")
        self.hub.set_status("w1", state="blocked", status="needs permission")
        [reply] = self.say("/status")
        self.assertIn("w1 blocked", reply)

    def test_a_stranger_gets_one_closed_answer_and_no_data(self):
        self.hub.join("w1", "claude")
        replies = self.say("/status", chat=222) + self.say("/status", chat=222)
        self.assertEqual(replies, ["closed"])

    def test_an_acting_command_needs_the_password_first(self):
        [reply] = self.say("/orch")
        self.assertIn("send the password", reply)
        self.assertEqual(self.launched, [])

    def test_unlock_deletes_the_password_message_and_opens_a_window(self):
        [reply] = self.say("/unlock s3cret")
        self.assertIn("unlocked", reply)
        self.assertIn(("deleteMessage", {"chat_id": OWNER_CHAT, "message_id": 7}), self.tg.calls)
        self.assertEqual(self.say("/orch"), ["orchestrator starting"])
        self.clock.tick(hours=5)
        self.assertIn("send the password", self.say("/orch")[0])

    def test_five_wrong_passwords_lock_the_bot_for_an_hour(self):
        for _ in range(5):
            self.say("/unlock nope")
        self.assertIn("locked", self.say("/unlock s3cret")[0])
        self.clock.tick(minutes=61)
        self.assertIn("unlocked", self.say("/unlock s3cret")[0])

    def test_no_password_opens_acting_commands_to_the_owner_chat(self):
        self.bot.settings = bot.Settings(token="t", owner_chat=OWNER_CHAT, password="")
        self.assertEqual(self.say("/orch"), ["orchestrator starting"])
        self.assertEqual(self.say("/orch", chat=222), ["closed"])


class PlainPasswordTest(BotCase):
    def deleted(self) -> int:
        return sum(1 for m, _ in self.tg.calls if m == "deleteMessage")

    def test_plain_password_unlocks_and_is_deleted(self):
        [reply] = self.say("s3cret")
        self.assertIn("unlocked", reply)
        self.assertEqual(self.deleted(), 1)
        self.assertEqual(self.say("/orch"), ["orchestrator starting"])

    def test_wrong_plain_text_while_locked_counts_a_failure_and_is_deleted(self):
        [reply] = self.say("hello")
        self.assertIn("wrong password (1/5)", reply)
        self.assertEqual(self.deleted(), 1)

    def test_password_sent_while_unlocked_is_deleted_again(self):
        self.say("s3cret")
        self.say("s3cret")
        self.assertEqual(self.deleted(), 2)

    def test_text_while_unlocked_gets_help_and_stays(self):
        self.say("s3cret")
        [reply] = self.say("hello")
        self.assertIn("/status", reply)
        self.assertEqual(self.deleted(), 1)

    def test_action_while_locked_runs_after_password(self):
        self.say("/orch")
        replies = self.say("s3cret")
        self.assertEqual(self.launched, ["orch"])
        self.assertIn("unlocked", replies[0])
        self.assertEqual(replies[-1], "orchestrator starting")

    def test_pending_action_older_than_10_min_is_dropped(self):
        self.say("/orch")
        self.clock.tick(minutes=11)
        self.assertEqual(len(self.say("s3cret")), 1)
        self.assertEqual(self.launched, [])

    def test_pending_action_runs_once(self):
        self.say("/orch")
        self.say("s3cret")
        self.bot._set("unlock_until", None)
        self.say("s3cret")
        self.assertEqual(self.launched, ["orch"])

    def test_the_offset_survives_a_restart_so_nothing_is_handled_twice(self):
        self.say("/status")
        again = bot.Bot(self.hub, self.bot.settings, api=self.tg, launcher=lambda: "x")
        self.tg.queue.append({"update_id": 1, "message": {"message_id": 1, "chat": {"id": OWNER_CHAT},
                                                          "text": "/status"}})
        before = len(self.tg.sent())
        again.poll_once(timeout=0)
        self.assertEqual(self.tg.sent()[before:], [])


class NotifyTest(BotCase):
    """Telegram gets questions only; everything else waits in /status."""

    ASKING = "asks you: Claude needs your permission to use AskUserQuestion"

    def learn(self) -> None:
        self.hub.join("w1", "claude")
        self.bot.poll_once(timeout=0)

    def later(self, **kw) -> None:
        self.clock.tick(**kw)
        self.bot.poll_once(timeout=0)

    def test_the_first_poll_learns_the_state_without_sending(self):
        self.hub.join("w1", "claude")
        self.hub.set_status("w1", state="blocked", status=self.ASKING)
        self.hub.post("w1", "an old question", to="owner", kind="question")
        self.clock.tick(minutes=10)
        self.bot.poll_once(timeout=0)
        self.later(minutes=10)
        self.assertEqual(self.tg.sent(), [])

    def test_states_that_ask_nothing_are_not_sent(self):
        self.learn()
        for state, status in (("working", ""), ("idle", ""), ("done", "finished"), ("blocked", "error: rate_limit"),
                              ("waiting", "Claude is waiting for your input"), ("waiting", "report ready")):
            with self.subTest(state=state, status=status):
                self.hub.set_status("w1", state=state, status=status)
                self.later(minutes=10)
                self.assertEqual(self.tg.sent(), [])

    def test_a_failed_run_is_not_sent(self):
        self.learn()
        self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, cwd, argv, log, report, state, started_at, "
                            "ended_at) VALUES ('w1', 'claude', 'orch', '/', '[]', '', '', 'failed', ?, ?)",
                            (self.clock().isoformat(), self.clock().isoformat()))
        self.later(minutes=10)
        self.assertEqual(self.tg.sent(), [])

    def test_a_question_open_in_a_session_is_sent_once_after_five_minutes(self):
        self.learn()
        self.hub.set_status("w1", state="blocked", status=self.ASKING)
        self.later(minutes=4)
        self.assertEqual(self.tg.sent(), [])
        self.later(minutes=1)
        self.later(minutes=30)
        self.assertEqual(self.tg.sent(), ["❓ w1 " + self.ASKING])

    def test_a_question_answered_within_five_minutes_is_not_sent(self):
        self.learn()
        self.hub.set_status("w1", state="blocked", status=self.ASKING)
        self.later(minutes=2)
        self.hub.set_status("w1", state="working")
        self.later(minutes=10)
        self.assertEqual(self.tg.sent(), [])

    def test_a_question_or_request_to_the_owner_is_sent_once_at_once(self):
        self.learn()
        self.hub.post("w1", "Deploy failed twice: retry or skip the window?", to="owner", kind="question")
        self.hub.post("w1", "Renew the Vault token", to="owner", kind="request")
        self.bot.poll_once(timeout=0)
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["❓ w1: Deploy failed twice: retry or skip the window?",
                                          "❓ w1: Renew the Vault token"])

    def test_a_workers_question_says_how_to_answer(self):
        self.learn()
        self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, cwd, argv, started_at) "
                            "VALUES ('w1', 'claude', 'orch', '/', '[]', ?)", (self.clock().isoformat(),))
        self.hub.post("w1", "Retry?", to="owner", kind="question")
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["❓ w1: Retry?\n/tell w1 <answer>"])

    def test_a_permission_request_to_the_owner_comes_once_with_its_buttons(self):
        self.learn()
        self.hub.db.execute("INSERT INTO runs (id, name, tool, orchestrator, cwd, argv, state, started_at, supervisor_pid) "
                            "VALUES (1, 'w1', 'antigravity', 'owner', '/', '[]', 'running', ?, ?)",
                            (self.clock().isoformat(), os.getpid()))
        permits.ask(self.hub, {"id": 1, "name": "w1", "orchestrator": "owner"}, "git push")
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["🔐 #1 w1 asks: git push"])

    def test_a_permission_request_of_another_machine_names_no_command_of_this_one(self):
        self.learn()
        self.hub.post("w1", "[pc#7] #1 w1 asks: git push — answer: asf-hub permit 1 allow|deny", to="owner",
                      kind="question", ref="perm:1")
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["❓ w1: [pc#7] #1 w1 asks: git push — answer it on the machine it runs on"])

    def test_other_messages_are_not_sent(self):
        self.learn()
        self.hub.join("orch", "claude")
        for to, kind in (("owner", "update"), ("owner", "done"), ("owner", "event"), ("all", "question"),
                         ("orch", "question")):
            self.hub.post("w1", "text", to=to, kind=kind)
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), [])

    def test_a_question_whose_sending_failed_is_sent_on_the_next_poll(self):
        self.learn()
        self.hub.post("w1", "Retry?", to="owner", kind="question")
        self.tg.failing.add("sendMessage")
        with self.assertRaises(RuntimeError):
            self.bot.poll_once(timeout=0)
        self.tg.failing.clear()
        self.tg.calls.clear()
        self.bot.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["❓ w1: Retry?"])


class PermissionTest(BotCase):
    def setUp(self):
        super().setUp()
        cur = self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, cwd, argv, started_at) "
                                  "VALUES ('w1', 'antigravity', 'orch', 'acme', 'ABC-1', '/w', '[]', ?)",
                                  (T0.isoformat(),))
        self.wrun = dict(self.hub.db.execute("SELECT * FROM runs WHERE id = ?", (cur.lastrowid,)).fetchone())
        self.hub.join("w1", "antigravity", project="acme")
        self.bot.poll_once(timeout=0)

    def ask(self) -> dict:
        p = permits.ask(self.hub, self.wrun, "git push origin HEAD", reason="git push: needs the owner's yes")
        self.bot.poll_once(timeout=0)
        return p

    def sends(self) -> list[dict]:
        return [p for m, p in self.tg.calls if m == "sendMessage"]

    def edits(self) -> list[str]:
        return [p["text"] for m, p in self.tg.calls if m == "editMessageText"]

    def press(self, data: str, chat: int = OWNER_CHAT) -> None:
        self.tg.press(data, chat)
        self.bot.poll_once(timeout=0)

    def test_new_request_is_sent_once_with_two_buttons(self):
        p = self.ask()
        self.bot.poll_once(timeout=0)
        [msg] = self.sends()
        self.assertEqual(msg["text"], f"🔐 #{p['id']} w1 asks: git push origin HEAD (git push: needs the owner's yes)")
        [[allow, deny]] = msg["reply_markup"]["inline_keyboard"]
        self.assertEqual((allow["callback_data"], deny["callback_data"]),
                         (f"perm:{p['id']}:allow", f"perm:{p['id']}:deny"))

    def test_callback_queries_are_polled(self):
        self.tg.calls.clear()
        self.bot.poll_once(timeout=0)
        self.assertIn("callback_query", self.bot.allowed_updates())

    def test_deny_button_decides_without_password(self):
        p = self.ask()
        self.press(f"perm:{p['id']}:deny")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "denied")
        self.assertTrue(any(m == "answerCallbackQuery" for m, _ in self.tg.calls))
        self.assertTrue(self.edits()[-1].startswith(f"✗ #{p['id']} w1: git push origin HEAD — denied by owner"))

    def test_allow_button_while_unlocked_allows(self):
        p = self.ask()
        self.say("s3cret")
        self.press(f"perm:{p['id']}:allow")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "allowed")
        self.assertTrue(self.edits()[-1].startswith(f"✓ #{p['id']} w1: git push origin HEAD — allowed by owner"))

    def test_allow_button_while_locked_runs_after_password(self):
        p = self.ask()
        self.press(f"perm:{p['id']}:allow")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "pending")
        self.assertIn("send the password", self.tg.sent()[-1])
        self.say("s3cret")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "allowed")

    def test_decision_in_session_edits_the_telegram_message(self):
        p = self.ask()
        permits.decide(self.hub, p["id"], True, "orch")
        self.bot.poll_once(timeout=0)
        self.bot.poll_once(timeout=0)
        self.assertEqual(len(self.edits()), 1)
        self.assertTrue(self.edits()[0].startswith(f"✓ #{p['id']} w1: git push origin HEAD — allowed by orch"))

    def test_gone_request_edits_the_message(self):
        p = self.ask()
        permits.close(self.hub, p["id"], "worker exited")
        self.bot.poll_once(timeout=0)
        self.assertIn("worker exited", self.edits()[-1])

    def test_button_on_decided_request_says_who_decided(self):
        p = self.ask()
        permits.decide(self.hub, p["id"], False, "orch")
        self.press(f"perm:{p['id']}:deny")
        answer = [prm for m, prm in self.tg.calls if m == "answerCallbackQuery"][-1]
        self.assertIn("already denied by orch", answer["text"])

    def test_callback_from_stranger_is_ignored(self):
        p = self.ask()
        self.press(f"perm:{p['id']}:deny", chat=222)
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "pending")

    def test_text_commands_allow_and_deny(self):
        p = self.ask()
        self.assertIn("send the password", self.say(f"/allow {p['id']}")[-1])
        self.say("s3cret")
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "allowed")
        q = self.ask()
        self.say(f"/deny {q['id']}")
        self.assertEqual(permits.get(self.hub, q["id"])["state"], "denied")

    def test_a_failing_telegram_call_on_one_update_does_not_stop_the_next(self):
        old = self.ask()
        permits.decide(self.hub, old["id"], False, "orch")
        self.tg.failing.add("answerCallbackQuery")
        self.tg.press(f"perm:{old['id']}:deny")
        self.bot.poll_once(timeout=0)
        new = self.ask()
        self.assertTrue(any(p["text"].startswith(f"🔐 #{new['id']}") for p in self.sends()))
        self.tg.failing.clear()
        before = len(self.tg.calls)
        self.bot.poll_once(timeout=0)
        self.assertFalse([m for m, _ in self.tg.calls[before:] if m == "answerCallbackQuery"])

    def test_a_failed_delete_of_the_password_still_unlocks(self):
        self.tg.failing.add("deleteMessage")
        self.say("s3cret")
        self.assertTrue(self.bot._unlocked())

    def test_request_of_a_dead_worker_is_edited_as_gone(self):
        p = self.ask()
        self.hub.db.execute("UPDATE runs SET state = 'running', pid = 999999, supervisor_pid = 999998")
        self.bot.poll_once(timeout=0)
        self.assertEqual(permits.get(self.hub, p["id"])["state"], "gone")
        self.assertIn("worker exited", self.edits()[-1])

    def test_the_workers_blocked_line_is_not_sent_twice(self):
        self.ask()
        [msg] = self.sends()
        self.assertIn("reply_markup", msg)


class NowTest(BotCase):
    def test_bot_now_needs_password_and_interrupts(self):
        cur = self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, cwd, argv, state, pid, "
                                  "started_at) VALUES ('w1', 'claude', 'orch', 'acme', 'ABC-1', '/w', '[]', 'running', "
                                  "?, ?)", (os.getpid(), T0.isoformat()))
        self.assertIsNotNone(cur.lastrowid)
        self.assertIn("send the password", self.say("/now w1 stop, wrong branch")[-1])
        self.say("s3cret")
        [m] = self.hub.take_personal("w1", ("request",))
        self.assertEqual((m["mode"], m["text"], m["sender"]), ("interrupt", "stop, wrong branch", "owner"))



class SmallFixesTest(BotCase):
    def add_run(self, project: str, state: str = "starting") -> dict:
        cur = self.hub.db.execute("INSERT INTO runs (name, tool, orchestrator, project, card, cwd, argv, started_at, "
                                  "state) VALUES ('w9', 'antigravity', 'orch', ?, 'ABC-9', '/w', '[]', ?, ?)",
                                  (project, T0.isoformat(), state))
        return dict(self.hub.db.execute("SELECT * FROM runs WHERE id = ?", (cur.lastrowid,)).fetchone())

    def test_a_sticker_while_locked_is_not_a_password_attempt(self):
        for _ in range(bot.MAX_FAILS):
            self.tg.message("")
            self.bot.poll_once(timeout=0)
        self.say("s3cret")
        self.assertTrue(self.bot._unlocked())

    def test_a_strangers_button_press_is_answered_with_nothing(self):
        self.tg.press("perm:1:allow", chat=555)
        self.bot.poll_once(timeout=0)
        self.assertEqual([p["text"] for m, p in self.tg.calls if m == "answerCallbackQuery"], [""])

    def test_a_project_bot_still_sends_a_request_with_no_project(self):
        acme = bot.Bot(self.hub, bot.Settings(token="t", owner_chat=OWNER_CHAT, password="p", name="acme",
                                               projects=["Acme"]), api=self.tg, launcher=lambda: "x")
        acme.poll_once(timeout=0)
        permits.ask(self.hub, self.add_run(""), "git push origin HEAD")
        acme.poll_once(timeout=0)
        self.assertTrue(any(text.startswith("🔐") for text in self.tg.sent()))

    def test_polls_are_short_while_a_worker_runs_so_requests_reach_telegram_fast(self):
        self.assertEqual(self.bot.poll_timeout(), bot.POLL_TIMEOUT)
        self.add_run("acme", state="running")
        self.assertEqual(self.bot.poll_timeout(), bot.SHORT_POLL)

class SettingsTest(unittest.TestCase):
    def test_settings_come_from_the_environment_then_the_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("ASF_BOT_TOKEN=file-token\nASF_BOT_OWNER_CHAT=42\n# comment\n", encoding="utf-8")
            with patch.dict(os.environ, {"ASF_BOT_PASSWORD": "pw"}, clear=True):
                s = bot.load_settings(env_file)
        self.assertEqual((s.token, s.owner_chat, s.password), ("file-token", 42, "pw"))

    def test_a_missing_token_names_the_variable(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "ASF_BOT_TOKEN"):
                bot.load_settings(Path(tmp) / ".env")


class ProjectBotsTest(BotCase):
    def test_a_named_bot_reads_its_own_env_file(self):
        bots = self.home / "hub" / ".." / "bots"
        bots.mkdir(parents=True)
        (bots / "acme.env").write_text("ASF_BOT_TOKEN=acme-token\nASF_BOT_OWNER_CHAT=5\n"
                                        "ASF_BOT_PROJECTS=Acme, web-api\nASF_BOT_ROOT=/work/Acme\n", encoding="utf-8")
        s = bot.load_settings(name="acme")
        self.assertEqual((s.name, s.token, s.owner_chat, s.projects, s.root),
                         ("acme", "acme-token", 5, ["Acme", "web-api"], "/work/Acme"))

    def test_a_project_bot_shows_and_notifies_only_its_projects(self):
        acme = bot.Bot(self.hub, bot.Settings(token="t", owner_chat=OWNER_CHAT, password="p", name="acme",
                                               projects=["Acme"]), api=self.tg, launcher=lambda: "x")
        self.hub.join("a", "claude", project="Acme")
        self.hub.join("b", "claude", project="Other")
        acme.poll_once(timeout=0)
        self.clock.tick(minutes=1)
        for name in ("a", "b"):
            self.hub.set_status(name, state="blocked", status="asks you: needs permission")
            self.hub.post(name, "Go on?", to="owner", kind="question", project="Acme" if name == "a" else "Other")
        self.clock.tick(minutes=5)
        acme.poll_once(timeout=0)
        self.assertEqual(self.tg.sent(), ["❓ a: Go on?", "❓ a asks you: needs permission"])
        self.tg.message("/status")
        acme.poll_once(timeout=0)
        self.assertIn("a blocked", self.tg.sent()[-1])
        self.assertNotIn("b blocked", self.tg.sent()[-1])

    def test_two_bots_on_one_hub_keep_separate_offsets(self):
        other = bot.Bot(self.hub, bot.Settings(token="t2", owner_chat=OWNER_CHAT, name="income"),
                        api=self.tg, launcher=lambda: "x")
        self.say("/status")
        self.tg.queue.append({"update_id": 1, "message": {"message_id": 1, "chat": {"id": OWNER_CHAT},
                                                          "text": "/status"}})
        before = len(self.tg.sent())
        other.poll_once(timeout=0)
        self.assertEqual(len(self.tg.sent()), before + 1)


class SetupTest(unittest.TestCase):
    def test_finding_the_chat_id_needs_only_the_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("ASF_BOT_TOKEN=t\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                s = bot.load_settings(env_file, require_chat=False)
        self.assertEqual((s.token, s.owner_chat), ("t", 0))

    def test_the_launch_agent_runs_the_marketplace_checkout_that_survives_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp) / ".claude/plugins/marketplaces/agentic-sdd-flow/plugins/agentic-sdd-flow"
            market.mkdir(parents=True)
            with patch.dict(os.environ, {"HOME": tmp, "ASF_HUB_DIR": str(Path(tmp) / "hub")}):
                plist = bot.launch_agent_plist(Path(tmp) / "cache/agentic-sdd-flow/0.8.0", "acme")
        self.assertIn(str(market / "scripts" / "asf-hub.py"), plist)
        self.assertNotIn("0.8.0", plist)


class OrchestratorProfileTest(unittest.TestCase):
    def test_the_profile_holds_only_the_hub_and_a_haiku_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            core = home / "core"
            with patch.dict(os.environ, {"HOME": str(home)}):
                directory = orchestrator.write_profile(core)
            mcp = json.loads((directory / ".mcp.json").read_text(encoding="utf-8"))
            self.assertEqual(list(mcp["mcpServers"]), ["asf-hub"])
            self.assertEqual(mcp["mcpServers"]["asf-hub"]["env"]["ASF_HUB_SESSION"], "orchestrator")
            settings = json.loads((directory / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["model"], "haiku")
            self.assertIn("Bash(git push:*)", settings["permissions"]["deny"])
            self.assertIn("hub_brief", (directory / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_the_launch_command_names_the_session_and_turns_on_remote_control(self):
        argv = orchestrator.session_argv("/bin/claude")
        self.assertEqual(argv[-5:-1], ["-n", "orchestrator", "--remote-control", "orchestrator"])
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)

    def test_launch_script_exports_wake(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}):
            ran: list[list[str]] = []
            hub = Hub(Path(tmp) / "hub.db")
            self.addCleanup(hub.close)
            orchestrator.launch(hub, Path(tmp) / "core", runner=ran.append, claude="/bin/claude",
                                name="orchestrator-acme")
            script = (Path(tmp) / ".agentic-sdd-flow" / "orchestrator-acme" / "launch.command").read_text(
                encoding="utf-8")
        self.assertIn("export ASF_HUB_WAKE=1\n", script)
        self.assertIn("export ASF_HUB_SESSION=orchestrator-acme\n", script)

    def test_the_session_opens_with_a_status_turn_so_the_wake_hook_is_armed(self):
        self.assertEqual(orchestrator.session_argv("/bin/claude")[-1], "status")

    def test_role_answers_hub_state_questions_and_relays_the_rest(self):
        self.assertIn("A question from a session about the hub's state", orchestrator.ROLE)
        self.assertIn("answer the session only with the owner's words", orchestrator.ROLE)

    def test_role_proposes_what_workers_learned(self):
        self.assertIn('"What to remember"', orchestrator.ROLE)
        self.assertIn("memory_propose", orchestrator.ROLE)

    def test_role_says_messages_arrive_on_their_own(self):
        self.assertIn("arrive on their own", orchestrator.ROLE)
        self.assertIn("asf-hub wait", orchestrator.ROLE)

    def test_each_bot_has_its_own_orchestrator_folder_and_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"HOME": tmp}):
                directory = orchestrator.write_profile(Path(tmp) / "core", name="orchestrator-acme",
                                                       root="/work/Acme")
            self.assertEqual(directory.name, "orchestrator-acme")
            mcp = json.loads((directory / ".mcp.json").read_text(encoding="utf-8"))
            self.assertEqual(mcp["mcpServers"]["asf-hub"]["env"]["ASF_HUB_SESSION"], "orchestrator-acme")
            self.assertIn("/work/Acme", (directory / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertEqual(orchestrator.session_argv("claude", "orchestrator-acme")[-2], "orchestrator-acme")

    def test_a_running_orchestrator_is_not_launched_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = Hub(Path(tmp) / "hub.db")
            self.addCleanup(hub.close)
            hub.join("orchestrator", "claude")
            hub.set_status("orchestrator", state="idle")
            opened: list[list[str]] = []
            with patch.dict(os.environ, {"HOME": tmp}):
                reply = orchestrator.launch(hub, Path(tmp) / "core", runner=lambda argv: opened.append(argv))
            self.assertIn("already running", reply)
            self.assertEqual(opened, [])


class ConnectionTest(unittest.TestCase):
    """Telegram connections that break while they are being made."""

    def api(self, *answers):
        self.pauses, answers = [], list(answers)

        def opener(req, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer)

        self.left = answers
        return bot.TelegramApi("t", opener=opener, sleep=self.pauses.append)

    def test_a_connection_reset_while_it_is_made_is_tried_again_at_once(self):
        reset = urllib.error.URLError(ConnectionResetError(54, "Connection reset by peer"))
        self.assertEqual(self.api(reset, reset, b'{"ok": true, "result": 7}')("getMe", {}), 7)
        self.assertEqual(self.pauses, [1, 2])

    def test_a_connection_that_keeps_breaking_is_reported(self):
        down = [urllib.error.URLError("no route") for _ in range(3)]
        with self.assertRaisesRegex(urllib.error.URLError, "no route"):
            self.api(*down)("getMe", {})
        self.assertEqual(self.left, [])

    def test_what_telegram_may_have_received_is_not_sent_twice(self):
        for error in (TimeoutError("The read operation timed out"), ConnectionResetError(54, "reset"),
                      urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None)):
            with self.subTest(error=error), self.assertRaises(type(error)):
                self.api(error, b'{"ok": true}')("sendMessage", {"text": "hi"})
            self.assertEqual(len(self.left), 1)


if __name__ == "__main__":
    unittest.main()
