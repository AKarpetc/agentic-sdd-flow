"""The macOS agent that keeps `asf-console run` alive."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from . import ConsoleError
from .hosts import console_dir

LABEL = "com.agentic-sdd-flow.console"
KEPT_ENV = ("PATH", "ASF_HUB_DIR", "ASF_CONSOLE_DIR", "CLAUDE_CONFIG_DIR")
START_TRIES = 20
TIMEOUT = 30


def _run(argv: list[str]) -> tuple[int, str]:
    out = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    return out.returncode, (out.stderr or out.stdout).strip()


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _check_macos() -> None:
    if sys.platform != "darwin":
        raise ConsoleError("the service is installed on macOS only: keep `asf-console run` alive yourself")


def _plist(plugin_root: Path) -> bytes:
    """Runs from the marketplace checkout when there is one: its path outlives plugin updates."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    market = claude / "plugins" / "marketplaces" / "agentic-sdd-flow" / "plugins" / "asf-console"
    root = market if market.is_dir() else plugin_root
    log = str(console_dir() / "console.log")
    return plistlib.dumps({
        "Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "StandardOutPath": log, "StandardErrorPath": log,
        "ProgramArguments": ["/usr/bin/env", "python3", str(root / "scripts" / "asf-console.py"), "run"],
        "EnvironmentVariables": {name: os.environ[name] for name in KEPT_ENV if os.environ.get(name)}})


def install(plugin_root: Path) -> Path:
    """Writes the agent with the caller's PATH, so the service finds claude and git, and (re)starts it."""
    _check_macos()
    path = _plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_plist(plugin_root))
    domain = f"gui/{os.getuid()}"
    _run(["launchctl", "bootout", f"{domain}/{LABEL}"])
    error = ""
    for _ in range(START_TRIES):  # launchd refuses the label until the stopped service is gone
        code, error = _run(["launchctl", "bootstrap", domain, str(path)])
        if code == 0:
            return path
        time.sleep(0.5)
    raise ConsoleError(f"launchd did not start {path}: {error}")


def restart() -> bool:
    """Restarts the installed service, so it reads hosts.json again; False when there is none."""
    if sys.platform != "darwin" or not _plist_path().exists():
        return False
    code, error = _run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"])
    if code != 0:
        raise ConsoleError(f"launchd did not restart the service: {error}")
    return True


def uninstall() -> Path:
    """Stops the service and removes its agent; hosts.json and the token stay."""
    _check_macos()
    path = _plist_path()
    _run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
    path.unlink(missing_ok=True)
    return path
