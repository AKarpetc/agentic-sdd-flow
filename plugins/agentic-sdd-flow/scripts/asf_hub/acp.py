"""Antigravity workers over the Agent Client Protocol (`agy acp`): the gate folder and the supervisor's client."""
from __future__ import annotations

import json
import shlex
from pathlib import Path

from . import gate
from .store import hub_dir

GATE_SCRIPT = Path(__file__).resolve().parents[1] / "agy-gate.py"
GATE_HOOK = "asf-worker-gate"


def write_gate(ask: dict | None = None, root: Path | None = None) -> Path:
    """Writes the folder given to `agy acp --add-dir`: .agents/hooks.json running the gate, and ask.json."""
    root = root or hub_dir().parent / "agy-gate"
    (root / ".agents").mkdir(parents=True, exist_ok=True)
    config = root / "ask.json"
    config.write_text(json.dumps(gate.merge_ask(ask), indent=2) + "\n", encoding="utf-8")
    command = f"python3 -I {shlex.quote(str(GATE_SCRIPT))} --config {shlex.quote(str(config))}"
    hooks = {GATE_HOOK: {"PreToolUse": [{"matcher": "*", "hooks": [{"command": command, "timeout": 5}]}]}}
    (root / ".agents" / "hooks.json").write_text(json.dumps(hooks, indent=2) + "\n", encoding="utf-8")
    return root
