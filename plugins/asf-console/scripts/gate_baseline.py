#!/usr/bin/env python3
"""Shared write-gate helper: block only newly introduced violations."""

from collections import Counter


def filter_new_violations(before, after, key_fn=None):
    """Return violations in `after` that exceed the baseline count in `before`.

    Each violation defaults to being keyed by `v["rule"]` (or `str(v)`).
    """
    key = key_fn or (lambda item: item["rule"] if isinstance(item, dict) and "rule" in item else str(item))
    budget = Counter(key(item) for item in (before or []))
    introduced = []
    for item in (after or []):
        k = key(item)
        if budget[k] > 0:
            budget[k] -= 1
        else:
            introduced.append(item)
    return introduced
