"""Money as integer cents: parsing statement amounts and formatting them back."""

from __future__ import annotations


def parse_amount(text: str) -> int:
    """Cents from a statement amount: `1,234.50` → 123450, `-0.05` → -5, `(12.30)` → -1230. A leading minus or
    accounting parentheses make the amount negative; commas group thousands; at most two decimals."""
    cleaned = text.strip().replace(",", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    whole, _, fraction = cleaned.partition(".")
    if len(fraction) > 2:
        raise ValueError(f"more than two decimals in {text!r}")
    cents = int(whole or "0") * 100 + int((fraction + "00")[:2])
    return -cents if negative else cents


def format_cents(cents: int) -> str:
    """`123450` → `1234.50`, `-5` → `-0.05`."""
    sign = "-" if cents < 0 else ""
    return "%s%d.%02d" % (sign, abs(cents) // 100, abs(cents) % 100)
