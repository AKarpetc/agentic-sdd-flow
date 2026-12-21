"""Where worker CLIs live when their installer leaves them off PATH."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def agy_home_bin() -> Path:
    """The Antigravity installer's bin folder."""
    return Path.home() / ".gemini" / "bin"


def missing_path_dirs(path: str) -> list[Path]:
    """Folders to append to `path` so every installed worker CLI resolves by name."""
    home_bin = agy_home_bin()
    agy = home_bin / "agy"
    if shutil.which("agy", path=path) or not (agy.is_file() and os.access(agy, os.X_OK)):
        return []
    return [home_bin]
