"""A Mac that sleeps and scheduled runs: the minute timer, the wake alarm and staying awake.

The alarm is `pmset schedule wake`, which only root may set. A sudoers rule the owner installs once lets this user set and
cancel wakes tagged asf-schedule and nothing else; without it runs start only while the Mac is awake."""
from __future__ import annotations

import getpass
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .store import HubError, hub_dir

LABEL = "com.agentic-sdd-flow.schedule"
TAG = "asf-schedule"
PMSET, SUDO, CAFFEINATE = "/usr/bin/pmset", "/usr/bin/sudo", "/usr/bin/caffeinate"
RULE_FILE = Path("/etc/sudoers.d") / TAG
LEAD = timedelta(minutes=2)
HOLD_SECONDS = 150
TIMEOUT = 20
START_TRIES = 20
KEPT_ENV = ("PATH", "LANG", "ASF_HUB_DIR", "ASF_MEMORY_DIR", "CLAUDE_CONFIG_DIR")
ALARM_RE = re.compile(rf"wake at (\d\d/\d\d/\d{{4}} \d\d:\d\d:\d\d) by '{TAG}'")
STAMP = "%m/%d/%y %H:%M:%S"

Run = Callable[[list[str]], "tuple[int, str]"]


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return out.returncode, (out.stdout if out.returncode == 0 else out.stderr or out.stdout).strip()


def is_mac() -> bool:
    return sys.platform == "darwin"


# ---------- the wake alarm ----------

def alarms(run: Run = _run) -> set[datetime]:
    """The wakes set for scheduled runs."""
    _, out = run([PMSET, "-g", "sched"])
    return {datetime.strptime(found, "%m/%d/%Y %H:%M:%S").astimezone(timezone.utc) for found in ALARM_RE.findall(out)}


def _wake(due: datetime) -> datetime:
    """The wake before a due time as its local stamp reads back: in the hour repeated in autumn it is the first one."""
    return (due - LEAD).astimezone().replace(tzinfo=None, microsecond=0).astimezone(timezone.utc)


def _pmset(verb: list[str], moment: datetime, run: Run) -> str:
    code, out = run([SUDO, "-n", PMSET, "schedule", *verb, moment.astimezone().strftime(STAMP), TAG])
    return "" if code == 0 else out or f"pmset exited with code {code}"


def sync(due: Iterable[datetime], now: datetime, run: Run = _run) -> str:
    """Sets a wake shortly before every due time and drops the others; returns what pmset or sudo refused."""
    have = alarms(run)
    want = {_wake(moment) for moment in due}
    refused = [_pmset(["cancel", "wake"], moment, run) for moment in sorted(have - want) if moment > now]
    refused += [_pmset(["wake"], moment, run) for moment in sorted(want - have) if moment > now]
    return next((text for text in refused if text), "")


def rule(user: str) -> str:
    """The sudoers rule: setting and cancelling this tag's wakes, with every argument spelled out."""
    two = "[0-9][0-9]"
    stamp = f"{two}/{two}/{two} {two}\\:{two}\\:{two} {TAG}"
    head = f"{user} ALL=(root) NOPASSWD: {PMSET} schedule"
    return f"{head} wake {stamp}\n{head} cancel wake {stamp}\n"


def rule_command(user: str | None = None) -> str:
    """The shell command that installs the rule. It carries the text itself: a file this user can write could be swapped
    before sudo reads it."""
    text = rule(user or getpass.getuser())
    with tempfile.NamedTemporaryFile("w", suffix=".sudoers", encoding="utf-8") as draft:
        draft.write(text)
        draft.flush()
        code, out = _run(["/usr/sbin/visudo", "-cf", draft.name]) if is_mac() else (0, "")
    if code != 0:
        raise HubError(f"visudo refuses the rule: {out}")
    write = f"umask 337; cat > {shlex.quote(str(RULE_FILE))}"
    return f"printf %s {shlex.quote(text)} | sudo sh -c {shlex.quote(write)}"


def allowed(run: Run = _run) -> bool:
    """True when the rule is installed: asked of sudo, which runs nothing."""
    return RULE_FILE.exists() and run([SUDO, "-n", "-l", PMSET, "schedule", "wake", "01/01/30 00:00:00", TAG])[0] == 0


def hold() -> None:
    """Keeps the Mac awake a little past the next tick; every tick renews it while it is needed."""
    subprocess.Popen([CAFFEINATE, "-i", "-s", "-t", str(HOLD_SECONDS)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def supply(run: Run = _run) -> tuple[bool, bool]:
    """Whether the Mac is on its charger, and whether its lid is shut."""
    plugged = "AC Power" in run([PMSET, "-g", "batt"])[1]
    return plugged, '"AppleClamshellState" = Yes' in run(["/usr/sbin/ioreg", "-r", "-k", "AppleClamshellState", "-d", "1"])[1]


# ---------- the minute timer ----------

def _agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _script(core_root: Path) -> Path:
    """The marketplace checkout's CLI when there is one: its path outlives plugin updates."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    market = claude / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "agentic-sdd-flow"
    return (market if (market / "scripts" / "asf_hub" / "schedule.py").is_file() else Path(core_root)) / "scripts" / "asf-hub.py"


def agent(core_root: Path) -> bytes:
    """The launchd agent. A calendar timer fires right after a wake; an interval timer loses what fell into the sleep."""
    log = str(hub_dir() / "schedule.log")
    return plistlib.dumps({
        "Label": LABEL, "StartCalendarInterval": {}, "RunAtLoad": True, "AbandonProcessGroup": True,
        "ProcessType": "Interactive", "StandardOutPath": log, "StandardErrorPath": log,
        "ProgramArguments": ["/usr/bin/env", "python3", str(_script(core_root)), "schedule", "tick"],
        "EnvironmentVariables": {name: os.environ[name] for name in KEPT_ENV if os.environ.get(name)}})


def _cron_line(core_root: Path) -> str:
    """The same tick for cron, which takes a bare % for a line break."""
    kept = {name: os.environ[name] for name in KEPT_ENV if os.environ.get(name)}
    words = [*(f"{name}={shlex.quote(value)}" for name, value in kept.items()), "python3", shlex.quote(str(_script(core_root))),
             "schedule", "tick", ">>", shlex.quote(str(hub_dir() / "schedule.log")), "2>&1"]
    return "* * * * * " + " ".join(words).replace("%", "\\%")


def install(core_root: Path) -> str:
    """Writes and starts the agent with the caller's PATH; elsewhere returns the cron line to add."""
    if not is_mac():
        return "add to crontab -e: " + _cron_line(core_root)
    path, domain = _agent_path(), f"gui/{os.getuid()}"
    path.parent.mkdir(parents=True, exist_ok=True)
    hub_dir().mkdir(parents=True, exist_ok=True)
    path.write_bytes(agent(core_root))
    _run(["launchctl", "bootout", f"{domain}/{LABEL}"])
    out = ""
    for _ in range(START_TRIES):  # launchd refuses the label until the stopped agent is gone
        code, out = _run(["launchctl", "bootstrap", domain, str(path)])
        if code == 0:
            return f"the minute timer runs: {path}"
        time.sleep(0.5)
    raise HubError(f"launchd did not start {path}: {out}")


def uninstall() -> str:
    if not is_mac():
        return "take the asf-hub schedule tick line out: crontab -e"
    path = _agent_path()
    _run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
    path.unlink(missing_ok=True)
    if RULE_FILE.exists():
        sync([], datetime.now(timezone.utc))
    return f"removed {path}; the alarm rule stays: sudo rm {RULE_FILE}"


def tool_found(name: str) -> bool:
    """Whether the timer will find the tool: in the PATH it was installed with."""
    try:
        path = plistlib.loads(_agent_path().read_bytes())["EnvironmentVariables"]["PATH"]
    except (OSError, KeyError, plistlib.InvalidFileException):
        path = None
    return shutil.which(name, path=path) is not None
