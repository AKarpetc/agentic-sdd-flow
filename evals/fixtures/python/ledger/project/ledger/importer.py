"""Reads a statement CSV (`id,date,description,amount`) into transactions."""

from __future__ import annotations

import csv
import datetime
from dataclasses import dataclass

from ledger.money import parse_amount


@dataclass(frozen=True)
class Transaction:
    id: str
    date: datetime.date
    description: str
    amount_cents: int


def load_transactions(path: str) -> list[Transaction]:
    """The statement's transactions in file order."""
    with open(path, newline="", encoding="utf-8") as handle:
        return [Transaction(row["id"], datetime.date.fromisoformat(row["date"]), row["description"],
                            parse_amount(row["amount"]))
                for row in csv.DictReader(handle)]
