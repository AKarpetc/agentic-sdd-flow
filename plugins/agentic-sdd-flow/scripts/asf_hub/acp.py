"""Antigravity workers over the Agent Client Protocol (`agy acp`): the gate folder and the supervisor's client."""
from __future__ import annotations

import json
import os
import queue
import tempfile
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO

from . import gate, permits
from .memory import memory_dir
from .redact import mask
from .store import MAX_STATUS, Hub, HubBusy, HubError, hub_dir

GATE_SCRIPT = Path(__file__).resolve().parents[1] / "agy-gate.py"
GATE_HOOK = "asf-worker-gate"


def gate_dir(project: str = "") -> Path:
    """The gate folder of a project's workers, beside the hub."""
    root = hub_dir().parent / "agy-gate"
    return root / project if project else root


def ask_path(root: Path) -> Path:
    """The gate's patterns, beside the folder agy may write to, never inside it."""
    return root.parent / f"{root.name}.ask.json"


def protected_paths() -> list[Path]:
    """What a worker's tool call may not touch without the owner: hub, memory, gates and the bots' settings, the
    whole ~/.agentic-sdd-flow when the hub lives there, and the files the bots' settings link to."""
    home = hub_dir().parent
    paths = [hub_dir(), memory_dir(), gate_dir(), home / "bots", home / ".env"]
    if home.name == ".agentic-sdd-flow":
        paths.append(home)
    for env in [home / ".env", *sorted((home / "bots").glob("*.env"))]:
        with suppress(OSError):
            if env.is_symlink():
                paths.append(env.resolve())
    return paths


def ensure_gate(launch: list[str]) -> None:
    """Writes the gate after --add-dir again before every launch, so an edit inside that folder never lasts."""
    if "--add-dir" not in launch or launch.index("--add-dir") + 1 >= len(launch):
        return
    root = Path(launch[launch.index("--add-dir") + 1])
    source = ask_path(root) if ask_path(root).exists() else root / "ask.json"
    try:
        ask = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ask = None
    write_gate(ask, root)


def _write_atomic(path: Path, text: str) -> None:
    """Another agy starting from the same gate never reads a half-written file."""
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_gate(ask: dict | None = None, root: Path | None = None) -> Path:
    """Writes the folder given to `agy acp --add-dir`: .agents/hooks.json running the gate; the patterns go beside
    it."""
    root = root or gate_dir()
    (root / ".agents").mkdir(parents=True, exist_ok=True)
    (root / "ask.json").unlink(missing_ok=True)
    config = ask_path(root)
    _write_atomic(config, json.dumps(gate.merge_ask(ask), indent=2) + "\n")
    protect = "".join(f" --protect {shlex.quote(str(p))}" for p in protected_paths())
    command = f"python3 -I {shlex.quote(str(GATE_SCRIPT))} --config {shlex.quote(str(config))}{protect}"
    hooks = {GATE_HOOK: {"PreToolUse": [{"matcher": "*", "hooks": [{"command": command, "timeout": 20}]}],
                         "PostToolUse": [{"matcher": "*", "hooks": [{"command": command + " --post", "timeout": 5}]}]}}
    _write_atomic(root / ".agents" / "hooks.json", json.dumps(hooks, indent=2) + "\n")
    return root


PIPES = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "text": True, "bufsize": 1,
         "encoding": "utf-8", "errors": "replace"}
STATUS_EVERY = timedelta(seconds=60)
SETUP_TIMEOUT = 120.0
EXIT_TIMEOUT = 10.0
NOT_SUPPORTED = -32601
HUB_SCRIPT = Path(__file__).resolve().parents[1] / "asf-hub.py"
_VALUE_FLAGS = {"--model": "model", "--conversation": "conversation", "-p": "prompt"}


RELAYED = 75


class AcpError(RuntimeError):
    """The agent answered a call with an error, or went away before answering."""


@dataclass
class AcpLaunch:
    launch: list[str]
    model: str | None = None
    conversation: str | None = None
    prompt: str = ""


def split_argv(argv: list[str]) -> AcpLaunch:
    """The stored worker argv: the `agy acp` command, then --model, --conversation and -p for the client."""
    out = AcpLaunch(launch=[])
    values: dict[str, str] = {}
    i = 0
    while i < len(argv):
        if argv[i] in _VALUE_FLAGS and i + 1 < len(argv):
            values[_VALUE_FLAGS[argv[i]]] = argv[i + 1]
            i += 2
            continue
        out.launch.append(argv[i])
        i += 1
    out.model, out.conversation = values.get("model"), values.get("conversation")
    out.prompt = values.get("prompt", "")
    return out


def _obj(value: object) -> dict:
    """The value when it is a JSON object, else an empty one: the agent's input is not trusted to be well formed."""
    return value if isinstance(value, dict) else {}


class _Session:
    """One worker conversation: a reader thread feeds a queue, the supervisor's thread answers and writes the hub."""

    def __init__(self, h: Hub, run: dict, proc: subprocess.Popen, log: IO[str], poll: float):
        self.h, self.run, self.proc, self.log, self.poll = h, run, proc, log, poll
        self.inbox: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.next_id = 0
        self.pending: dict[int, dict] = {}
        self.status_at: datetime | None = None
        self.relay: dict | None = None
        self.cancelled = False
        self.sid = ""
        threading.Thread(target=self._read, daemon=True).start()

    def _write_log(self, line: str) -> None:
        """Appends a line; a message of the protocol gets the time `at` in front, which the protocol itself lacks."""
        if line.startswith('{"'):
            line = f'{{"at": "{self.h.clock().isoformat(timespec="milliseconds")}", {line[1:]}'
        with self.lock:
            self.log.write(line if line.endswith("\n") else line + "\n")
            self.log.flush()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._write_log(line)
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self.inbox.put(msg)
        self.inbox.put(None)

    def send(self, msg: dict) -> None:
        line = json.dumps(msg, ensure_ascii=False)
        self._write_log(line)
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise AcpError(f"the agent closed its input: {exc}") from exc

    def call(self, method: str, params: dict, timeout: float | None = SETUP_TIMEOUT) -> dict:
        """Sends a request and handles everything else until its answer; an error answer raises AcpError."""
        self.next_id += 1
        my_id = self.next_id
        self.send({"jsonrpc": "2.0", "id": my_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout if timeout is not None else None
        try:
            return self._wait_answer(method, my_id, deadline, timeout)
        except Exception:
            # The call is abandoned and the agent stopped: nobody is left to answer what is still open.
            self._close_pending("worker exited", answer=False)
            raise

    def _wait_answer(self, method: str, my_id: int, deadline: float | None, timeout: float | None) -> dict:
        """The one waiting loop: the call's answer, the agent's messages, and each open permission request answered
        as soon as the owner decides it."""
        late = f"no answer to {method} in {int(timeout or 0)} s"
        while True:
            self._answer_decided()
            left = None if deadline is None else max(deadline - time.monotonic(), 0.0)
            if self.pending:
                left = self.poll if left is None else min(left, self.poll)
            try:
                msg = self.inbox.get(timeout=left)
            except queue.Empty:
                if deadline is not None and time.monotonic() >= deadline:
                    self._close_pending("turn timed out")
                    raise AcpError(late) from None
                continue
            if msg is None:
                self._close_pending("worker exited", answer=False)
                raise AcpError(f"the agent exited before answering {method}")
            if msg.get("id") == my_id and "method" not in msg:
                # The turn ended while asking: the open questions no longer stand.
                self._close_pending("turn ended")
                if "error" in msg:
                    raise AcpError(f"{method}: {(msg['error'] or {}).get('message') or msg['error']}")
                return msg.get("result") or {}
            if deadline is not None and time.monotonic() >= deadline:
                self._close_pending("turn timed out")
                raise AcpError(late)
            self.handle(msg)

    def handle(self, msg: dict) -> None:
        method = msg.get("method")
        if method == "session/update":
            self._update(_obj(_obj(msg.get("params")).get("update")))
        elif method == "session/request_permission" and "id" in msg:
            self._ask(msg)
        elif method and "id" in msg:
            self.send({"jsonrpc": "2.0", "id": msg["id"],
                       "error": {"code": NOT_SUPPORTED, "message": f"{method} is not supported by this client"}})

    def _update(self, update: dict) -> None:
        kind = update.get("sessionUpdate")
        if kind == "tool_call":
            now = self.h.clock()
            if self.status_at and now - self.status_at < STATUS_EVERY:
                return
            if ((self.h.session(self.run["name"]) or {}).get("state") or "idle") not in ("idle", "working"):
                return
            self.status_at = now
            what = f"{update.get('kind') or 'tool'}: {update.get('title') or update.get('name') or '?'}"
            self.h.set_status(self.run["name"], "working", mask(what, MAX_STATUS))
        elif kind == "usage_update":
            self._relay_check(update)
            turn = _obj(_obj(update.get("_meta")).get("antigravity")).get("turnUsage")
            if isinstance(turn, dict):
                self.store_usage(turn)

    def _relay_check(self, update: dict) -> None:
        """At the relay threshold, cancels the turn once so a handoff prompt can follow in this session."""
        used, size = update.get("used"), update.get("size")
        if not self.relay or self.cancelled or not isinstance(used, int) or not isinstance(size, int) or size <= 0:
            return
        if used / size >= float(self.relay["at"]):
            self.cancelled = True
            self._write_log(f"[acp] context {round(used / size * 100)}%: cancelling the turn for a handoff")
            self.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.sid}})

    def store_usage(self, usage: dict) -> None:
        self.h.db.execute("UPDATE runs SET usage = ? WHERE id = ?", (json.dumps(usage), self.run["id"]))

    def _ask(self, msg: dict) -> None:
        """Puts the agent's request to the owner and keeps it open; the waiting loop answers it."""
        params = _obj(msg.get("params"))
        call = _obj(params.get("toolCall"))
        trigger = _obj(_obj(_obj(_obj(params.get("_meta")).get("antigravity")).get("autoReview")).get("trigger"))
        perm = permits.ask(self.h, self.run, str(call.get("title") or call.get("name") or ""),
                           reason=str(trigger.get("detail") or ""),
                           detail=json.dumps(call.get("rawInput") or {}, ensure_ascii=False))
        self.pending[perm["id"]] = msg

    def _answer_decided(self) -> None:
        for perm_id in list(self.pending):
            try:
                state = permits.get(self.h, perm_id)["state"]
            except (HubBusy, HubError, sqlite3.OperationalError):
                continue
            if state != "pending":
                self._reply(perm_id, state)

    def _close_pending(self, why: str, answer: bool = True) -> None:
        """Closes every open request in the hub first, then tells the agent each one is cancelled."""
        for perm_id in self.pending:
            try:
                permits.close(self.h, perm_id, why)
            except (HubBusy, HubError, sqlite3.OperationalError) as exc:
                self._write_log(f"[acp] #{perm_id} not closed in the hub ({why}): {exc}")
        for perm_id in list(self.pending):
            if answer:
                with suppress(AcpError):
                    self._reply(perm_id, "gone")
            else:
                self.pending.pop(perm_id)

    def _reply(self, perm_id: int, state: str) -> None:
        msg = self.pending.pop(perm_id)
        pick = permission_option(_obj(msg.get("params")).get("options") or [], state)
        if state in ANSWERS and not pick:
            self._write_log(f"[acp] no {ANSWERS[state]} option offered for #{perm_id}: answering cancelled")
        outcome = {"outcome": "selected", "optionId": pick["optionId"]} if pick else {"outcome": "cancelled"}
        self.send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})


ANSWERS = {"allowed": "allow", "denied": "reject"}


def permission_option(options: list, state: str) -> dict | None:
    """The option for the owner's answer: the one-off kind first, so a yes never becomes a standing grant."""
    prefix = ANSWERS.get(state)
    if not prefix:
        return None
    kinds = [o for o in options if isinstance(o, dict)]
    once = next((o for o in kinds if o.get("kind") == f"{prefix}_once"), None)
    return once or next((o for o in kinds if str(o.get("kind") or "").startswith(prefix)
                         and not str(o.get("kind")).endswith("_always")), None)


def hub_mcp_server(name: str) -> dict:
    """The asf-hub MCP server for the worker, in its own session name."""
    return {"name": "asf-hub", "command": sys.executable, "args": [str(HUB_SCRIPT), "mcp"],
            "env": [{"name": "ASF_HUB_SESSION", "value": name}, {"name": "ASF_HUB_DIR", "value": str(hub_dir())},
                    {"name": "ASF_MEMORY_DIR", "value": str(memory_dir())}, {"name": "ASF_HUB_TOOL", "value": "antigravity"}]}


def drive(h: Hub, run: dict, proc: subprocess.Popen, launch: AcpLaunch, log: IO[str], poll: float = 2.0,
          relay: dict | None = None) -> int:
    """Runs one prompt turn of a started `agy acp` to its end: 0 on end_turn, 1 on anything else. With `relay`
    ({at, prompt, timeout}) a turn cancelled at the threshold is followed by the handoff prompt: RELAYED."""
    s = _Session(h, run, proc, log, poll)
    s.relay = relay
    code = 1
    try:
        s.call("initialize", {"protocolVersion": 1,
                              "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                                     "terminal": False}})
        servers = [hub_mcp_server(run["name"])]
        if launch.conversation:
            s.call("session/load", {"sessionId": launch.conversation, "cwd": run["cwd"], "mcpServers": servers})
            sid = launch.conversation
        else:
            sid = str(s.call("session/new", {"cwd": run["cwd"], "mcpServers": servers}).get("sessionId") or "")
            if not sid:
                raise AcpError("session/new returned no sessionId")
        h.db.execute("UPDATE runs SET conversation = ? WHERE id = ?", (sid, run["id"]))
        s.sid = sid
        s.call("session/set_mode", {"sessionId": sid, "modeId": "auto"})
        if launch.model:
            s.call("session/set_config_option", {"sessionId": sid, "configId": "model", "value": launch.model})
        result = s.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": launch.prompt}]},
                        timeout=None)
        if isinstance(result.get("usage"), dict):
            s.store_usage(result["usage"])
        stop = result.get("stopReason")
        code = 0 if stop == "end_turn" else 1
        if relay and s.cancelled and stop == "cancelled":
            s._write_log("[acp] handoff turn")
            try:
                s.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": relay["prompt"]}]},
                       timeout=float(relay.get("timeout") or 600))
            except AcpError as exc:
                s._write_log(f"[acp] handoff turn: {exc}")
            return RELAYED
        if code:
            s._write_log(f"[acp] turn ended with stopReason {stop}")
    except AcpError as exc:
        s._write_log(f"[acp] {exc}")
    finally:
        with suppress(OSError):
            if proc.stdin:
                proc.stdin.close()
        stop_agent(proc)
    return code


def stop_agent(proc: subprocess.Popen) -> None:
    """Waits for the agent to leave, SIGTERM and SIGKILL to it when it does not, then ends what is left of its process
    group, so nothing it started outlives it in the worktree a successor takes over."""
    try:
        _end_agent(proc)
    finally:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, sig)
                time.sleep(GROUP_GRACE)


GROUP_GRACE = 0.5


def _end_agent(proc: subprocess.Popen) -> None:
    for sig in (None, signal.SIGTERM, signal.SIGKILL):
        if sig is not None:
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                with suppress(ProcessLookupError):
                    proc.send_signal(sig)
        try:
            proc.wait(timeout=EXIT_TIMEOUT)
            return
        except subprocess.TimeoutExpired:
            continue
