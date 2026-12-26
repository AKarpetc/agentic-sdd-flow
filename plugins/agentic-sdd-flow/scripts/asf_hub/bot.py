"""Hub bot: Telegram without a model — the brief, questions to the owner and guarded commands.

Only the owner's chat is served. Reading (/status, /notes) needs nothing; acting (/orch, /stop, /tell) needs ASF_BOT_PASSWORD
sent as a plain message when one is set: a 4-hour window ending by local midnight, an hour's lockout after five wrong
passwords; an action sent while locked runs once the password follows within 10 minutes. The bot's offset, window and
what it already notified live in the hub's meta table, so a restart neither repeats nor loses."""
from __future__ import annotations

import hmac
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import ASKS, brief, dispatch, notes, permits
from .redact import scrub
from .store import OWNER, Hub, HubError, hub_dir, local_time

API = "https://api.telegram.org"
POLL_TIMEOUT = 25
SHORT_POLL = 3
NOTES_SHOWN = 15
CHUNK = 4000
RETRY_PAUSES = (1, 2)
WINDOW = timedelta(hours=4)
LOCKOUT = timedelta(hours=1)
MAX_FAILS = 5
STRANGER_WINDOW = timedelta(hours=1)
PENDING_TTL = timedelta(minutes=10)
BUTTON_RE = re.compile(r"perm:(\d+):(allow|deny)\Z")
DECIDED = {"allowed": "✓", "denied": "✗", "gone": "—"}
ASKING_STATES = ("blocked", "waiting")
ASKED_KINDS = ("question", "request")
UNANSWERED = timedelta(minutes=5)
HELP = ("/status — who needs you, who works, failed runs\n"
        "/notes [words] — notes the sessions left; /notes <id> — one whole note\n"
        "<password> — open acting commands for 4 h (the message is deleted)\n"
        "/lock — close them now\n"
        "/orch — start the orchestrator; talk to it in the Claude app (Remote Control)\n"
        "/tell <worker> <text> — an instruction to a worker, read at its next step\n"
        "/now <worker> <text> — the same, ending the worker's current turn\n"
        "/allow <id>, /deny <id> — answer a worker's permission request (or press its buttons)\n"
        "/stop <worker> — stop a worker")


@dataclass
class Settings:
    token: str
    owner_chat: int
    password: str = ""
    name: str = "default"
    projects: list[str] = field(default_factory=list)
    root: str = ""

    @property
    def orchestrator(self) -> str:
        return "orchestrator" if self.name == "default" else f"orchestrator-{self.name}"


def env_file(name: str = "default") -> Path:
    """~/.agentic-sdd-flow/.env for the default bot, ~/.agentic-sdd-flow/bots/<name>.env for a named one."""
    base = hub_dir().parent
    return base / ".env" if name == "default" else base / "bots" / f"{name}.env"


def _read_env(path: Path) -> dict[str, str]:
    values = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values


def load_settings(path: Path | None = None, name: str | None = None, require_chat: bool = True) -> Settings:
    """A bot's settings: ASF_BOT_TOKEN, ASF_BOT_OWNER_CHAT, ASF_BOT_PASSWORD, ASF_BOT_PROJECTS, ASF_BOT_ROOT.

    The default bot also reads them from the environment; a named bot only from its own file."""
    name = name or "default"
    path = path or env_file(name)
    file_values = _read_env(path)

    def value(key: str) -> str:
        own = os.environ.get(key) if name == "default" else None
        return own or file_values.get(key, "")

    token = value("ASF_BOT_TOKEN")
    if not token:
        raise ValueError(f"ASF_BOT_TOKEN is not set: put the BotFather token in {path}")
    chat = value("ASF_BOT_OWNER_CHAT")
    if not require_chat and not chat:
        chat = "0"
    if not chat.lstrip("-").isdigit():
        raise ValueError(f"ASF_BOT_OWNER_CHAT is not set in {path}: write to the bot, run `asf-hub bot chats`")
    projects = [p.strip() for p in value("ASF_BOT_PROJECTS").split(",") if p.strip()]
    return Settings(token=token, owner_chat=int(chat), password=value("ASF_BOT_PASSWORD"), name=name,
                    projects=projects, root=value("ASF_BOT_ROOT"))


class TelegramApi:
    """Bot API calls over urllib; a reply with ok=false raises RuntimeError with Telegram's description."""

    def __init__(self, token: str, opener: Callable[..., Any] = urllib.request.urlopen,
                 sleep: Callable[[float], None] = time.sleep):
        self.token, self.opener, self.sleep = token, opener, sleep

    def __call__(self, method: str, params: dict) -> Any:
        timeout = float(params.get("timeout", 0)) + 15
        req = urllib.request.Request(f"{API}/bot{self.token}/{method}", data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        with self._open(req, timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description', 'error')}")
        return data.get("result")

    def _open(self, req: urllib.request.Request, timeout: float) -> Any:
        """Tries again at once when the connection breaks while it is made. URLError means the request did not go out
        whole, so nothing is done twice; a failure after that is raised."""
        for pause in RETRY_PAUSES:
            try:
                return self.opener(req, timeout=timeout)
            except urllib.error.HTTPError:
                raise
            except urllib.error.URLError:
                self.sleep(pause)
        return self.opener(req, timeout=timeout)


def _midnight(now: datetime) -> datetime:
    local = now.astimezone()
    return (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


class Bot:
    def __init__(self, hub: Hub, settings: Settings, api: Callable[[str, dict], Any] | None = None,
                 launcher: Callable[[], str] | None = None, log: Callable[[str], None] | None = None):
        self.hub, self.settings = hub, settings
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.api = api or TelegramApi(settings.token)
        self.launcher = launcher or (lambda: "no orchestrator launcher configured")
        self.hub.join(OWNER, "human")

    # ---------- state in the hub's meta table ----------

    def _key(self, key: str) -> str:
        return f"bot:{self.settings.name}:{key}"

    def _get(self, key: str) -> str | None:
        row = self.hub.db.execute("SELECT value FROM meta WHERE key = ?", (self._key(key),)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str | None) -> None:
        if value is None:
            self.hub.db.execute("DELETE FROM meta WHERE key = ?", (self._key(key),))
        else:
            self.hub.db.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (self._key(key), value))

    def _time(self, key: str) -> datetime | None:
        raw = self._get(key)
        return datetime.fromisoformat(raw) if raw else None

    # ---------- Telegram ----------

    def send(self, text: str) -> None:
        """Sends the text in chunks with credentials masked: it leaves the machine."""
        text = scrub(text)
        for start in range(0, len(text), CHUNK):
            self.api("sendMessage", {"chat_id": self.settings.owner_chat, "text": text[start:start + CHUNK]})

    def poll_timeout(self) -> int:
        """Short while a worker runs, so its permission request is not held behind a long poll."""
        alive = self.hub.db.execute("SELECT 1 FROM runs WHERE state IN ({}) LIMIT 1".format(  # noqa: S608
            ", ".join("?" * len(dispatch.ALIVE_STATES))), dispatch.ALIVE_STATES).fetchone()
        return SHORT_POLL if alive else POLL_TIMEOUT

    def poll_once(self, timeout: int | None = None) -> int:
        """One getUpdates round, then notifications; returns how many updates it handled."""
        timeout = self.poll_timeout() if timeout is None else timeout
        offset = int(self._get("offset") or 0)
        updates = self.api("getUpdates", {"offset": offset + 1, "timeout": timeout,
                                          "allowed_updates": self.allowed_updates()}) or []
        for update in updates:
            self._set("offset", str(update["update_id"]))
            try:
                if "callback_query" in update:
                    self.button(update["callback_query"])
                else:
                    self.handle(update.get("message") or {})
            except HubError as exc:
                self.send(str(exc))
            except Exception as exc:  # noqa: BLE001 — one bad update must not stop the next or the notifications
                self.log(f"update {update.get('update_id')} failed: {exc}")
        self.notify()
        return len(updates)

    def allowed_updates(self) -> list[str]:
        return ["message", "callback_query"]

    # ---------- commands ----------

    def handle(self, msg: dict) -> None:
        chat = (msg.get("chat") or {}).get("id")
        text = str(msg.get("text") or "").strip()
        if chat != self.settings.owner_chat:
            self._stranger(chat)
            return
        if not text:
            return
        if not text.startswith("/"):
            self._plain(msg, text)
            return
        command, _, rest = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        if command in ("/start", "/help"):
            self.send(HELP)
        elif command == "/status":
            self.send("\n".join(brief.lines(brief.collect(self.hub, self.settings.projects))))
        elif command == "/notes":
            self.send(self._notes(rest.strip()))
        elif command == "/unlock":
            if rest:
                self._delete(msg)
            self._password(rest.strip())
        elif command == "/lock":
            self._set("unlock_until", None)
            self.send("locked")
        elif command in ("/orch", "/stop", "/tell", "/now", "/allow"):
            self.send(self._act(command, rest.strip()))
        elif command == "/deny":
            self.send(self._decide(rest.strip(), False))
        else:
            self.send("For a conversation open the orchestrator in the Claude app (/orch starts it).\n\n" + HELP)

    def _notes(self, words: str) -> str:
        """The latest notes of the bot's projects, or one whole note by its id."""
        projects = self.settings.projects
        if words.isdigit():
            note = notes.get(self.hub, int(words))
            if projects and not notes.belongs(note, projects):
                return f"note {words} belongs to another project"
            return notes.whole(note)
        rows = notes.find(self.hub, projects or None, words)
        more = [f"{len(rows) - NOTES_SHOWN} more: /notes <words>"] if len(rows) > NOTES_SHOWN else []
        return "\n".join([f"[{n['id']}] {n['project']} · {n['title']}" for n in rows[:NOTES_SHOWN]] + more) or "no notes"

    def button(self, query: dict) -> None:
        """A press on a permission request's button: Deny at once, Allow inside the password window."""
        if (query.get("from") or {}).get("id") != self.settings.owner_chat:
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": ""})
            return
        found = BUTTON_RE.match(str(query.get("data") or ""))
        if not found:
            reply = "unknown button"
        elif found.group(2) == "deny":
            reply = self._decide(found.group(1), False)
        else:
            reply = self._act("/allow", found.group(1))
            if reply.startswith("send the password"):
                self.send(reply)
        self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": reply[:200]})

    def _decide(self, perm_id: str, allow: bool) -> str:
        if not perm_id.isdigit():
            return ("/allow" if allow else "/deny") + " <id>: the number after # in the request"
        try:
            p = permits.decide(self.hub, int(perm_id), allow, OWNER)
        except HubError as exc:
            return str(exc)
        return f"#{p['id']} {p['state']}: {p['worker']} {p['title']}"

    def _delete(self, msg: dict) -> None:
        try:
            self.api("deleteMessage", {"chat_id": self.settings.owner_chat, "message_id": msg.get("message_id")})
        except RuntimeError as exc:
            self.log(f"could not delete message {msg.get('message_id')}: {exc}")

    def _plain(self, msg: dict, text: str) -> None:
        """Plain text is the password while locked; sent again while open it is only deleted."""
        password = self.settings.password
        if password and not self._unlocked():
            self._delete(msg)
            self._password(text)
        elif password and hmac.compare_digest(text.encode("utf-8"), password.encode("utf-8")):
            self._delete(msg)
        else:
            self.send("For a conversation open the orchestrator in the Claude app (/orch starts it).\n\n" + HELP)

    def _password(self, password: str) -> None:
        self.send(self._unlock(password))
        if self._unlocked():
            done = self._run_pending()
            if done:
                self.send(done)

    def _run_pending(self) -> str | None:
        """The action sent while locked, once, if it is at most 10 minutes old."""
        raw = self._get("pending_action")
        self._set("pending_action", None)
        if not raw:
            return None
        pending = json.loads(raw)
        if self.hub.clock() - datetime.fromisoformat(pending["at"]) > PENDING_TTL:
            return None
        return self._act(pending["command"], pending["rest"])

    def _stranger(self, chat: object) -> None:
        last = self._time(f"stranger:{chat}")
        now = self.hub.clock()
        if last and now - last < STRANGER_WINDOW:
            return
        self._set(f"stranger:{chat}", now.isoformat())
        self.api("sendMessage", {"chat_id": chat, "text": "closed"})

    def _unlock(self, password: str) -> str:
        if not self.settings.password:
            return "no password is set: acting commands are open"
        now = self.hub.clock()
        lockout = self._time("lockout_until")
        if lockout and now < lockout:
            return f"locked after {MAX_FAILS} wrong passwords until {lockout.astimezone():%H:%M}"
        if not hmac.compare_digest(password.encode("utf-8"), self.settings.password.encode("utf-8")):
            fails = int(self._get("fails") or 0) + 1
            if fails >= MAX_FAILS:
                self._set("fails", "0")
                self._set("lockout_until", (now + LOCKOUT).isoformat())
                return f"wrong password; locked for {int(LOCKOUT.total_seconds() // 3600)} h"
            self._set("fails", str(fails))
            return f"wrong password ({fails}/{MAX_FAILS})"
        until = min(now + WINDOW, _midnight(now))
        self._set("fails", "0")
        self._set("unlock_until", until.isoformat())
        return f"unlocked until {until.astimezone():%H:%M}"

    def _unlocked(self) -> bool:
        if not self.settings.password:
            return True
        until = self._time("unlock_until")
        return bool(until) and self.hub.clock() < until

    def _act(self, command: str, rest: str) -> str:
        if not self._unlocked():
            self._set("pending_action", json.dumps({"command": command, "rest": rest,
                                                    "at": self.hub.clock().isoformat()}))
            return f"send the password to run {command}"
        if command == "/orch":
            return self.launcher()
        if command == "/allow":
            return self._decide(rest, True)
        worker, _, text = rest.partition(" ")
        if not worker:
            return f"{command} <worker>" + (" <text>" if command in ("/tell", "/now") else "")
        if command == "/stop":
            row = dispatch.stop(self.hub, worker, OWNER)
            return f"stopped {row['name']}"
        out = dispatch.tell(self.hub, worker, OWNER, text, now=command == "/now")
        if out["how"] != "message":
            return f"{worker}: resuming its conversation"
        return f"{worker}: " + ("ending its turn with your message" if command == "/now"
                                else "gets it at its next step")

    # ---------- notifications ----------

    def notify(self) -> None:
        """Questions only: messages to the owner, questions a session left open for UNANSWERED, permission requests."""
        keep = set(self.settings.projects)
        self._notify_messages(keep)
        self._notify_open_questions(keep)
        self._set("init", "1")
        self._notify_permissions([*keep, ""] if keep else None)

    def _notify_messages(self, keep: set[str]) -> None:
        """Each new question or request to the owner; the first poll only learns where the hub's messages end."""
        last = self._get("asked")
        if last is None:
            self._set("asked", str(self.hub.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]))
            return
        rows = self.hub.db.execute("SELECT id, sender, project, kind, text, ref FROM messages WHERE id > ? AND recipient = ? "
                                   "ORDER BY id", (int(last), OWNER)).fetchall()
        for m in rows:
            if m["kind"] in ASKED_KINDS and (not keep or m["project"] in keep or not m["project"]):
                text = self._question(m)
                if text:
                    self.send(f"❓ {m['sender']}: {text}")
            self._set("asked", str(m["id"]))

    def _question(self, m: sqlite3.Row) -> str:
        """The question with the way to answer it; empty for a permission request, which comes with its buttons."""
        if m["ref"].startswith("perm:"):
            number = m["ref"].partition(":")[2]
            if self.hub.db.execute("SELECT 1 FROM permissions WHERE id = ? AND worker = ?", (number, m["sender"])).fetchone():
                return ""
            # Another machine's request: its number means nothing to the commands of this one.
            return m["text"].partition(" — answer: ")[0] + " — answer it on the machine it runs on"
        worker = self.hub.db.execute("SELECT 1 FROM runs WHERE name = ? LIMIT 1", (m["sender"],)).fetchone()
        return m["text"] + (f"\n/tell {m['sender']} <answer>" if worker else "")

    def _notify_open_questions(self, keep: set[str]) -> None:
        first = self._get("init") is None
        for s in self.hub.sessions():
            if s["state"] not in ASKING_STATES or not s["status"].startswith(ASKS) or (keep and s["project"] not in keep):
                continue
            signature = f"{s['state']}|{s['status_at']}"
            if self._get(f"seen:{s['name']}") == signature:
                continue
            if not first:
                if self.hub.clock() - datetime.fromisoformat(s["status_at"]) < UNANSWERED:
                    continue
                self.send(f"❓ {s['name']} {s['status']}")
            self._set(f"seen:{s['name']}", signature)

    def _notify_permissions(self, projects: list[str] | None) -> None:
        """Each new request once with Allow/Deny buttons; once decided anywhere, its message shows the outcome."""
        dispatch.close_orphan_permits(self.hub)
        for p in permits.pending(self.hub, projects):
            if self._get(f"perm:{p['id']}") is not None:
                continue
            buttons = [[{"text": "Allow", "callback_data": f"perm:{p['id']}:allow"},
                        {"text": "Deny", "callback_data": f"perm:{p['id']}:deny"}]]
            sent = self.api("sendMessage", {"chat_id": self.settings.owner_chat, "text": "🔐 " + permits.line(p),
                                            "reply_markup": {"inline_keyboard": buttons}})
            self._set(f"perm:{p['id']}", str((sent or {}).get("message_id") or 0))
        for p in permits.decided(self.hub):
            message_id = self._get(f"perm:{p['id']}")
            if message_id is None or self._get(f"perm-done:{p['id']}"):
                continue
            self._set(f"perm-done:{p['id']}", "1")
            outcome = p["decided_by"] if p["state"] == "gone" else f"{p['state']} by {p['decided_by']}"
            text = (f"{DECIDED.get(p['state'], '·')} #{p['id']} {p['worker']}: {p['title']} — {outcome} "
                    f"{local_time(p['decided_at'], '%H:%M')}")
            try:
                self.api("editMessageText", {"chat_id": self.settings.owner_chat, "message_id": int(message_id),
                                             "text": text})
            except RuntimeError:
                self.send(text)


def run_forever(bot: Bot, log: Callable[[str], None]) -> None:
    """Polls until killed; a failed round is logged and retried after a pause."""
    while True:
        try:
            bot.poll_once()
        except Exception as exc:  # noqa: BLE001 — the loop must outlive a network or Telegram error
            log(f"poll failed: {exc}")
            time.sleep(5)


LAUNCH_AGENT = "com.agentic-sdd-flow.hub-bot"


def launch_agent_label(name: str = "default") -> str:
    return LAUNCH_AGENT if name == "default" else f"{LAUNCH_AGENT}.{name}"


def launch_agent_plist(core_root: Path, name: str = "default") -> str:
    """A launchd agent that keeps `asf-hub bot run --name <name>` alive, from the marketplace checkout when there is one."""
    log = hub_dir() / f"bot-{name}.log"
    market = Path.home() / ".claude" / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "agentic-sdd-flow"
    root = market if market.is_dir() else Path(core_root)
    args = ["/usr/bin/env", "python3", str(root / "scripts" / "asf-hub.py"), "bot", "run", "--name", name]
    items = "".join(f"\n    <string>{a}</string>" for a in args)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{launch_agent_label(name)}</string>
  <key>ProgramArguments</key>
  <array>{items}
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""
