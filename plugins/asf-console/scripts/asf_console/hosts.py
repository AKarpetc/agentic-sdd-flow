"""The machines the console works with: ~/.agentic-sdd-flow/console/hosts.json."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import ConsoleError

DEFAULT_PORT = 8766
DEFAULT_HOME = "mac" if sys.platform == "darwin" else "pc"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,15}\Z")
RESERVED = ("origin", "upstream")
TOOLS = ("claude", "antigravity")
REMOTE_TOOLS = ("claude",)  # nobody answers the permission requests of Antigravity on another machine


@dataclass(frozen=True)
class HostConfig:
    """One machine: its projects by name; `ssh` is empty for this machine. `agent` is the command that starts the console
    there; without it the installed plugin is used."""
    name: str
    projects: dict[str, Path] = field(default_factory=dict)
    ssh: tuple[str, ...] = ()
    shell: str = ""
    tools: tuple[str, ...] = TOOLS
    agent: str = ""


@dataclass(frozen=True)
class Config:
    home: str
    port: int
    hosts: tuple[HostConfig, ...]

    @property
    def others(self) -> tuple[HostConfig, ...]:
        """The machines reached over ssh."""
        return tuple(h for h in self.hosts if h.name != self.home)

    @property
    def local(self) -> HostConfig:
        """This machine."""
        return next(h for h in self.hosts if h.name == self.home)


def console_dir() -> Path:
    """Where the console keeps hosts.json, its token and its log; ASF_CONSOLE_DIR moves it."""
    path = os.environ.get("ASF_CONSOLE_DIR")
    return Path(path).expanduser() if path else Path.home() / ".agentic-sdd-flow" / "console"


def _path() -> Path:
    return console_dir() / "hosts.json"


def _fail(what: str) -> ConsoleError:
    return ConsoleError(f"{_path()}: {what}")


def _strings(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise _fail(f"{where} must be a list of strings")
    return tuple(value)


def _host(name: str, raw: object, home: bool) -> HostConfig:
    where = f"hosts.{name}"
    if not NAME_RE.match(name) or name in RESERVED:
        raise _fail(f'host name "{name}": up to 16 lowercase letters, digits and "-", not {" or ".join(RESERVED)}')
    if not isinstance(raw, dict):
        raise _fail(f"{where} must be an object")
    projects = raw.get("projects", {})
    if not isinstance(projects, dict):
        raise _fail(f"{where}.projects must map a project name to its folder")
    paths = {}
    for project, folder in projects.items():
        if not isinstance(folder, str) or not folder:
            raise _fail(f"{where}.projects.{project} must be the project's folder")
        paths[project] = Path(folder).expanduser() if home else Path(folder)
    ssh = _strings(raw.get("ssh", []), f"{where}.ssh")
    if home and ssh:
        raise _fail(f"{where}.ssh: the home machine is reached without ssh")
    if not home and not ssh:
        raise _fail(f'{where}.ssh must be the command that connects, e.g. ["ssh", "user@pc"]')
    shell, agent = raw.get("shell", ""), raw.get("agent", "")
    if not isinstance(shell, str) or not isinstance(agent, str):
        raise _fail(f"{where}: shell and agent must be strings")
    allowed = TOOLS if home else REMOTE_TOOLS
    tools = _strings(raw.get("tools", list(allowed)), f"{where}.tools")
    if set(tools) - set(allowed):
        raise _fail(f"{where}.tools: only {' and '.join(allowed)}")
    return HostConfig(name, paths, ssh, shell, tools, agent)


def load() -> Config:
    """The checked config; without the file, this machine alone with no projects."""
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config(DEFAULT_HOME, DEFAULT_PORT, (HostConfig(DEFAULT_HOME),))
    except (OSError, ValueError) as exc:
        raise _fail(str(exc)) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("hosts"), dict):
        raise _fail("hosts must map a machine name to its settings")
    home = raw.get("home")
    if not isinstance(home, str):
        raise _fail("home must name this machine")
    if home not in raw["hosts"]:
        raise _fail(f'home is "{home}", but hosts has no such machine')
    port = raw.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise _fail("port must be a number from 1024 to 65535")
    return Config(home, port, tuple(_host(name, value, name == home) for name, value in raw["hosts"].items()))


def git_remote_clash(config: Config, remotes: dict[str, list[str]]) -> list[str]:
    """Machines named like a git remote of a project: their branches would land among the remote's."""
    return [f'{project}: a git remote is called "{host.name}" too, rename the machine'
            for project, names in remotes.items() for host in config.others if host.name in names]


def write_default() -> Path:
    """Creates hosts.json with this machine and no projects, unless the file exists; returns its path."""
    path = _path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"home": DEFAULT_HOME, "hosts": {DEFAULT_HOME: {"projects": {}}}}, indent=2) + "\n",
                        encoding="utf-8")
    return path
