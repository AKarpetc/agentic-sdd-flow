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

TOKEN_RE = re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|glpat-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}"
                      r"|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})"
                      r"|\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"
                      r"|(?i:\b(password|passwd|token|secret|api[_-]?key)\s*[=:]\s*\S+)")


def contains_secret(text: str) -> bool:
    """True for a known token shape, a credential assignment or a password in a URL; paths and names pass."""
    return bool(TOKEN_RE.search(text) or URL_CREDENTIALS_RE.search(text))
