#!/usr/bin/env python3
"""Entry point of the session hub CLI: asf-hub <command>."""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from asf_hub.cli import main

    sys.exit(main())
