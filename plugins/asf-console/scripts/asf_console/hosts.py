"""The machines the console works with: ~/.agentic-sdd-flow/console/hosts.json."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import ConsoleError, clones

DEFAULT_PORT = 8766
DEFAULT_HOME = "mac" if sys.platform == "darwin" else "pc"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,15}\Z")
RESERVED = ("origin", "upstream")
ALL = "all"
TOOLS = ("claude", "antigravity")
REMOTE_TOOLS = ("claude",)  # nobody answers the permission requests of Antigravity on another machine


@dataclass(frozen=True)
class HostConfig:
    """One machine: its projects by name; `ssh` is empty for this machine. `agent` is the command that starts the console
    there; without it the installed plugin is used. Clones are looked for in `roots`: of another machine those of the
    `wanted` projects, by the address of their origin."""
    name: str
    projects: dict[str, Path] = field(default_factory=dict)
    ssh: tuple[str, ...] = ()
    shell: str = ""
    tools: tuple[str, ...] = TOOLS
    agent: str = ""
    roots: tuple[Path, ...] = ()
    wanted: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    home: str
    port: int
    hosts: tuple[HostConfig, ...]
    placement: dict[str, tuple[str, ...]] = field(default_factory=dict)
    known: tuple[str, ...] = ()  # every project some machine has, whether it may run there or not

    @property
    def strangers(self) -> tuple[str, ...]:
        """Names in `placement` that no machine knows: most likely a slip, and the project falls under `*`."""
        return tuple(project for project in self.placement if project != "*" and project not in self.known)

    def machines_of(self, project: str) -> tuple[str, ...]:
        """Where the project may run: by its own rule, else by the one for `*`, else where hosts.json lists it."""
        rule = self.placement.get(project) or self.placement.get("*")
        return rule or tuple(h.name for h in self.hosts if project in h.projects)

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
    roots = tuple(Path(root).expanduser() if home else Path(root)
                  for root in _strings(raw.get("roots", []), f"{where}.roots"))
    if home:
        listed = {path.resolve() for path in paths.values()}  # a clone has one name, or a rule could be got round
        found = clones.by_name(roots)
        paths = {**{name: path for name, path in found.items() if path.resolve() not in listed}, **paths}
    return HostConfig(name, paths, ssh, shell, tools, agent, roots)


def _placement(raw: object, names: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict):
        raise _fail('placement must map a project, or "*" for the others, to its machines')
    rules = {}
    for project, rule in raw.items():
        machines = names if rule == ALL else tuple(rule) if isinstance(rule, list) else ()
        if not machines or any(name not in names for name in machines):
            raise _fail(f'placement.{project} must be "{ALL}" or a list of machines: {", ".join(names)}')
        rules[project] = tuple(name for name in names if name in machines)
    return rules


def _with_wanted(config: Config) -> Config:
    """Tells every other machine only of the projects that may run there; those without a path are looked for there."""
    home = config.local.projects
    found = []
    for host in config.hosts:
        if host.name != config.home and config.placement:
            allowed = [p for p in {**home, **host.projects} if host.name in config.machines_of(p)]
            host = replace(host, projects={p: host.projects[p] for p in allowed if p in host.projects},
                           wanted={p: clones.address(clones.origin(home[p])) for p in allowed if p not in host.projects})
        found.append(host)
    known = {project for host in config.hosts for project in host.projects}
    return replace(config, hosts=tuple(found), known=tuple(sorted(known)))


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
    machines = tuple(_host(name, value, name == home) for name, value in raw["hosts"].items())
    placement = _placement(raw.get("placement", {}), tuple(raw["hosts"]))
    return _with_wanted(Config(home, port, machines, placement))


def place(project: str, machines: list[str]) -> None:
    """Changes the rule of a project, or of `*`, in hosts.json; a rule that does not hold leaves the file as it was."""
    write_default()
    config = load()
    if project != "*" and project not in config.known:
        raise ConsoleError(f'no project "{project}": hosts.json knows {", ".join(config.known)}')
    if ALL in machines and len(machines) > 1:
        raise ConsoleError(f'"{ALL}" stands alone: it already means every machine')
    rule: object = ALL if machines == [ALL] else machines
    _placement({project: rule}, tuple(h.name for h in config.hosts))
    path = _path()
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.setdefault("placement", {})[project] = rule
    draft = path.with_name(f"{path.name}.new")
    draft.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(draft, path)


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
