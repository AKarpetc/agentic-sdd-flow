"""One connection to another computer: a process whose stdin and stdout carry lines of JSON."""
from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import subprocess
import threading
import time
from collections import deque
from typing import Any

from asf_hub.resources import NoRoom
from asf_hub.store import HubBusy, HubError

NOISE_LINES = 5
END_SECONDS = 3


class TryLater(HubError):
    """The other machine could not do it now, for example because its hub is busy; nothing was decided."""


class Disconnected(HubError):
    """No answer; `sent` tells that the request may have been done there."""

    def __init__(self, text: str, sent: bool = False):
        super().__init__(text)
        self.sent = sent


ERRORS = {"room": NoRoom, "busy": HubBusy, "later": TryLater}


class Link:
    """Starts `argv`, writes `script` to its shell and then talks to the program the script starts."""

    def __init__(self, name: str, argv: list[str], script: str):
        self.name = name
        self.reason = ""
        self._heard = time.monotonic()
        self._waiting: dict[str, queue.Queue] = {}
        self._lock = threading.Lock()
        self._noise: deque[str] = deque(maxlen=NOISE_LINES)
        self._out: queue.Queue[str | None] = queue.Queue()
        try:
            self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          text=True, encoding="utf-8", errors="replace", start_new_session=True)
        except OSError as exc:
            raise Disconnected(f"{name}: {exc}") from exc
        self._out.put(script + "\n")
        self._threads = [threading.Thread(target=target, name=f"link-{name}", daemon=True)
                         for target in (self._write, self._read, self._read_errors)]
        for thread in self._threads:
            thread.start()

    @property
    def alive(self) -> bool:
        return not self.reason

    def call(self, request: str, method: str, params: dict, timeout: float) -> Any:
        """The result of one request. A computer that said nothing at all meanwhile ends the connection; one that
        answered others is only slow with this."""
        asked = time.monotonic()
        box: queue.Queue[dict | None] = queue.Queue(1)
        with self._lock:
            if self.reason:
                raise Disconnected(self.reason)
            self._waiting[request] = box
        self._out.put(json.dumps({"id": request, "method": method, "params": params}) + "\n")
        try:
            answer = box.get(timeout=timeout)
        except queue.Empty:
            slow = f"{self.name} did not answer {method} within {timeout:g} s"
            if self._heard >= asked:
                with self._lock:
                    self._waiting.pop(request, None)
                raise Disconnected(slow, sent=True) from None
            self.close(slow)
            answer = None
        if answer is None:
            raise Disconnected(self.reason, sent=True)
        if answer.get("ok"):
            return answer.get("result")
        raise ERRORS.get(str(answer.get("kind")), HubError)(str(answer.get("error") or f"{self.name}: no reason given"))

    def close(self, reason: str = "closed") -> None:
        """Ends the connection; requests that wait get no answer."""
        with self._lock:
            if self.reason:
                return
            self.reason = reason
            waiting, self._waiting = self._waiting, {}
        for box in waiting.values():
            box.put(None)
        self._out.put(None)
        threading.Thread(target=self._reap, name=f"link-{self.name}-end", daemon=True).start()

    def _reap(self) -> None:
        """Closing its input ends the far program after what it has begun; a stuck ssh is killed."""
        for sig in (None, signal.SIGTERM, signal.SIGKILL):
            if sig is not None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(self._proc.pid, sig)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._proc.wait(END_SECONDS)
                return

    def _write(self) -> None:
        pipe = self._proc.stdin
        assert pipe is not None
        with contextlib.suppress(OSError, ValueError):  # the reader reports a broken connection
            while (line := self._out.get()) is not None:
                pipe.write(line)
                pipe.flush()
        with contextlib.suppress(OSError):
            pipe.close()

    def _read(self) -> None:
        pipe = self._proc.stdout
        assert pipe is not None
        for line in pipe:
            self._heard = time.monotonic()
            try:
                answer = json.loads(line)
            except ValueError:
                answer = None
            box = None
            if isinstance(answer, dict):
                with self._lock:
                    box = self._waiting.pop(str(answer.get("id")), None)
            if box is not None:
                box.put(answer)
            elif not isinstance(answer, dict) and line.strip():  # an answer that came too late is no explanation
                self._noise.append(line.strip())
        self._threads[2].join(END_SECONDS)
        last = f": {self._noise[-1][:300]}" if self._noise else ""
        self.close(f"the connection to {self.name} ended{last}")

    def _read_errors(self) -> None:
        pipe = self._proc.stderr
        assert pipe is not None
        for line in pipe:
            if line.strip():
                self._noise.append(line.strip())
