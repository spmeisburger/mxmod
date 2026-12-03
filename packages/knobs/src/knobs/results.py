"""Shared helpers for results, whichever backend measured them: per-image series in bins, as
the digest's plots draw them."""

from __future__ import annotations

import math
from typing import Any

MAX_BINS = 100  # without an oscillation width: per-image series in at most this many bins
BIN_DEGREES = 5.0  # a bin's rotation: the digest's plots draw one column per bin
MIN_BINS = 20  # sweeps under 100°: narrower bins, so there are this many (one per image below that)


def binned(
    values: list[float | None],
    first: int,
    max_bins: int = MAX_BINS,
    digits: int = 4,
    osc: float | None = None,
) -> dict[str, Any]:
    """A per-image series in bins, each the mean of its images with data (None if none has). With
    the oscillation width `osc`: bins of 5° (round(5 / osc) images), narrowed for a sweep under 100°
    so there are 20 (one per image below 20 images); the digest's plots draw one column per bin, so
    they show what's recorded. Without it: at most max_bins bins. `first` is the first image."""
    n = len(values)
    if osc:
        size = max(1, round(BIN_DEGREES / float(osc)))
        if math.ceil(n / size) < MIN_BINS:
            size = max(1, n // MIN_BINS)
    else:
        size = max(1, math.ceil(n / max_bins))
    out = []
    for start in range(0, n, size):
        chunk = [v for v in values[start : start + size] if v is not None]
        out.append(round(sum(chunk) / len(chunk), digits) if chunk else None)
    series = {"first": first, "last": first + n - 1, "bin": size, "values": out}
    if osc is not None:
        series["osc"] = round(float(osc), 6)
    return series
