"""Credentials out of short texts that leave the machine: statuses, permission requests, Telegram lines."""
from __future__ import annotations

import re

SECRET_RE = re.compile(r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization)\b(\s*[=:]\s*|\s+)\S+"
                       r"|\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{16,})"
                       r"|\b[A-Za-z0-9+/_-]{32,}={0,2}")
URL_CREDENTIALS_RE = re.compile(r"(?<=://)[^/\s:@]+:[^@\s/]+(?=@)")


def mask(text: str, limit: int = 200) -> str:
    """The text with credentials replaced by ***, cut to `limit` characters."""
    masked = SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***" if m.group(1) else "***",
                           URL_CREDENTIALS_RE.sub("***", text))
    return masked[:limit]
