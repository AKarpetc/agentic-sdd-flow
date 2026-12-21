#!/usr/bin/env python3
"""SessionStart hook: puts worker CLIs installed off PATH (agy in ~/.gemini/bin) on the session's Bash PATH.

Writes to CLAUDE_ENV_FILE once per folder; exit 0 and no output on every path."""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    sys.stdin.read()
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return 0
    from asf_hub import tools

    try:
        target = Path(env_file)
        known = target.read_text(encoding="utf-8") if target.exists() else ""
        lines = [f'export PATH="$PATH":{shlex.quote(str(d))}\n'
                 for d in tools.missing_path_dirs(os.environ.get("PATH", ""))]
        new = [line for line in lines if line not in known]
        if new:
            with target.open("a", encoding="utf-8") as out:
                out.writelines(new)
    except OSError as exc:
        print(f"tool-path: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
