"""Worker context relay: measure the window, hand the work over, start a fresh successor."""
from __future__ import annotations

BIG_WINDOW = 1_000_000


def window(model: str, windows: dict, used: int) -> int:
    """The window of the model: the longest configured key found in its name, else the default; a log that
    already used more than that means the big window."""
    keys = sorted((k for k in windows if k != "default" and k in (model or "")), key=len, reverse=True)
    size = int(windows[keys[0]] if keys else windows.get("default", 200000))
    return BIG_WINDOW if used > size else size


def fill(ctx: dict, windows: dict) -> float:
    """The share of the window in use, 0..1."""
    size = ctx.get("size") or window(ctx.get("model") or "", windows, int(ctx.get("used") or 0))
    return int(ctx.get("used") or 0) / size if size else 0.0


def enabled(orch: dict | None) -> bool:
    """True when the orchestration block asks for relay: a threshold above 0."""
    return bool(orch) and float(((orch or {}).get("relay") or {}).get("at") or 0) > 0
