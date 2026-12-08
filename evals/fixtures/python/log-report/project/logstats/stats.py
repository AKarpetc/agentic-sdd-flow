"""Order statistics over latency samples."""

from __future__ import annotations


def percentile(values: list[int], p: float) -> int:
    """The nearest-rank percentile: the smallest value such that at least `p` percent of the values are less
    than or equal to it. `p` is in (0, 100]; `values` is not empty."""
    if not values:
        raise ValueError("percentile of an empty list")
    if not 0 < p <= 100:
        raise ValueError(f"p must be in (0, 100], got {p!r}")
    ordered = sorted(values)
    index = int(p / 100 * len(ordered))
    return ordered[min(index, len(ordered) - 1)]
