"""Credentials out of short texts that leave the machine: statuses, permission requests, Telegram lines."""
from __future__ import annotations

import re

SECRET_RE = re.compile(r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization)\b(\s*[=:]\s*|\s+)\S+"
                       r"|\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{16,})"
                       r"|\b[A-Za-z0-9+/_-]{32,}={0,2}")
URL_CREDENTIALS_RE = re.compile(r"(?<=://)[^/\s:@]{1,200}:[^@\s/]{1,500}(?=@)")


def mask(text: str, limit: int = 200) -> str:
    """The text with credentials replaced by ***, cut to `limit` characters."""
    masked = SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***" if m.group(1) else "***",
                           URL_CREDENTIALS_RE.sub("***", text))
    return scrub(masked)[:limit]


KEY_WORDS = r"(?:password|passwd|pwd|token|secret|api[_-]?key|private[_-]?key|access[_-]?key)"
QUOTE = r"\\?[\"']"
# Every repeat that may fail after it is bounded: a transcript holds unbroken runs of many thousand characters.
TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|glpat-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|hv[sb]\.[A-Za-z0-9_-]{20,})"
    r"|-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----"
    r"(?:(?:(?!-----)[\s\S]){0,20000}-----END [A-Z ]{0,40}PRIVATE KEY-----|[A-Za-z0-9+/=\s]{0,20000})"
    r"|\beyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,8000}\.[A-Za-z0-9_-]{8,}"
    r"|\b(?:Basic|Bearer)\s{1,20}[A-Za-z0-9._~+/=-]{12,}"
    r"|(?i:\bauthorization\s{0,20}:\s{0,20}(?:token|basic|bearer|digest)\s{1,20}(?=[^\s\"']{0,200}[0-9])[^\s\"']{6,})"
    r"|(?i:\b(?:x-api-key|(?:private|job|deploy|x-auth|x-vault)-token)\s{0,20}:\s{0,20}[^\s\"']{6,})"
    rf"|(?i:{KEY_WORDS}[A-Za-z0-9_]{{0,64}}{QUOTE}\s{{0,20}}:\s{{0,20}}{QUOTE}[^\"'\n]{{3,}})"
    rf"|(?i:{KEY_WORDS}[A-Za-z0-9_]{{0,64}}\s{{0,20}}=\s{{0,20}}[\"']?[^\s\"']{{3,}})"
    rf"|(?i:{KEY_WORDS}[A-Za-z0-9_]{{0,64}}\s{{0,20}}:\s{{0,20}}[\"']?(?=[^\s\"']{{0,200}}[0-9!@#$%^&*+/=])"
    r"[^\s\"']{6,})")
OPTION_RE = re.compile(
    rf"(?i:(--(?:[a-z0-9]{{1,20}}-){{0,3}}{KEY_WORDS}\s{{1,20}})(?!-)[^\s]{{3,}})"
    r"|(\b(?:sqlcmd|bcp)\b[^\n|;&]{0,300}?\s-P\s{0,20})[^\s]{3,}"
    r"|(\b(?:mysql|mysqldump|mariadb)\b[^\n|;&]{0,300}?\s-p)[^\s]{3,}"
    r"|(\bsshpass\s{1,20}-p\s{0,20})[^\s]{3,}"
    r"|(\bcurl\b[^\n|;&]{0,300}?\s(?:-u|--user)\s{0,20}[^\s:]{1,100}:)[^\s]{3,}")


def scrub(text: str) -> str:
    """The whole text with known token shapes, credential assignments, password options of commands and passwords in
    URLs replaced by ***."""
    text = TOKEN_RE.sub("***", URL_CREDENTIALS_RE.sub("***", text))
    return OPTION_RE.sub(lambda m: next(group for group in m.groups() if group) + "***", text)


def contains_secret(text: str) -> bool:
    """True for a known token shape, a credential assignment or a password in a URL; paths and names pass."""
    return bool(TOKEN_RE.search(text) or URL_CREDENTIALS_RE.search(text))
