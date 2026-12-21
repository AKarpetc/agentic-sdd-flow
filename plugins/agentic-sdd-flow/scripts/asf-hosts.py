#!/usr/bin/env python3
"""Entry point of asf-hosts: Antigravity copies of the project's .claude/ sources."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from asf_hosts.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
