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
    return TOKEN_RE.sub("***", masked)[:limit]


KEY_WORDS = r"(?:password|passwd|pwd|token|secret|api[_-]?key|private[_-]?key|access[_-]?key)"
TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|glpat-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|\b(?:Basic|Bearer)\s+[A-Za-z0-9._~+/=-]{12,}"
    rf"|(?i:[A-Za-z0-9_]*{KEY_WORDS}[A-Za-z0-9_]*\s*=\s*[\"']?[^\s\"']{{3,}})"
    rf"|(?i:[A-Za-z0-9_]*{KEY_WORDS}[A-Za-z0-9_]*\s*:\s*[\"']?(?=[^\s\"']*[0-9!@#$%^&*+/=])[^\s\"']{{6,}})")


def scrub(text: str) -> str:
    """The whole text with known token shapes, credential assignments and passwords in URLs replaced by ***."""
    return TOKEN_RE.sub("***", URL_CREDENTIALS_RE.sub("***", text))


def contains_secret(text: str) -> bool:
    """True for a known token shape, a credential assignment or a password in a URL; paths and names pass."""
    return bool(TOKEN_RE.search(text) or URL_CREDENTIALS_RE.search(text))
