"""Another computer for the tests: the real agent in its own process with its own home and hub, without ssh."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import _paths

from asf_console.hosts import HostConfig
from asf_hub.store import Hub

ENTRY = Path(_paths.CONSOLE_SCRIPTS) / "asf-console.py"
CLAUDE = """#!/bin/sh
echo '{"type":"system","subtype":"init","session_id":"0f0e0d0c-1111-2222-3333-444455556666"}'
[ -f "$CLAUDE_STUB" ] && . "$CLAUDE_STUB"
exec sleep 60
"""


def git(folder: Path, *argv: str) -> str:
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *argv],
                          check=True, capture_output=True, text=True, timeout=20).stdout.strip()


def origin(tmp: Path) -> Path:
    """A bare repository with one commit on main."""
    bare, seed = tmp / "origin.git", tmp / "seed"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, timeout=20)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True, timeout=20)
    (seed / "a.txt").write_text("one\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "one")
    git(seed, "push", "-q", str(bare), "main")
    return bare


class Computer:
    """A folder that plays a computer: home, hub, a clone of `origin` and a `claude` that only sleeps."""

    def __init__(self, tmp: Path, name: str, bare: Path, noise: str = ""):
        self.name, self.home = name, tmp / name
        self.src = self.home / "src"
        self.src.mkdir(parents=True)
        self.repo = self.src / "acme-api"
        subprocess.run(["git", "clone", "-q", str(bare), str(self.repo)], check=True, timeout=20)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            git(self.repo, "config", key, value)
        claude = self.home / "claude"
        claude.write_text(CLAUDE)
        claude.chmod(0o755)
        (self.src / ".claude").mkdir()
        (self.src / ".claude" / "agentic-sdd-flow.json").write_text(json.dumps(
            {"orchestration": {"tools": {"claude": {"command": str(claude)}}}}))
        (self.home / ".bash_profile").write_text(noise)
        self.stub = self.home / "stub.sh"
        self.env = {"HOME": str(self.home), "ASF_HUB_DIR": str(self.home / "hub"), "ASF_HUB_RESOURCES": "off",
                    "ASF_CONSOLE_DIR": str(self.home / "console"), "ASF_MEMORY_DIR": str(self.home / "memory"),
                    "CLAUDE_CONFIG_DIR": str(self.home / ".claude"), "CLAUDE_STUB": str(self.stub)}

    def config(self, agent: str | None = None, **kw) -> HostConfig:
        ssh = ("env", "-u", "ASF_HUB_WORKER", "-u", "ASF_HUB_SESSION", *(f"{k}={v}" for k, v in self.env.items()),
               "sh", "-c")
        return HostConfig(self.name, {"acme-api": self.repo}, ssh=ssh, tools=("claude",),
                          agent=agent or f"{sys.executable} {ENTRY}", **kw)

    def hub(self) -> Hub:
        return Hub(self.home / "hub" / "hub.db")

    def rows(self, sql: str, *args) -> list[dict]:
        hub = self.hub()
        try:
            return [dict(r) for r in hub.db.execute(sql, args)]
        finally:
            hub.close()

    def kill_workers(self) -> None:
        if not (self.home / "hub" / "hub.db").exists():
            return
        for run in self.rows("SELECT pid, supervisor_pid FROM runs WHERE ended_at IS NULL"):
            for pid in (run["pid"], run["supervisor_pid"]):
                if pid and pid != os.getpid():
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        continue
