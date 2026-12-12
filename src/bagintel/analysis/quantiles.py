"""Bounded-memory quantiles for inter-message periods.

Values are kept exactly (8 bytes each) up to ``exact_limit``. Past that the sketch
switches to a logarithmic histogram whose bins are 1% wide, so any reported quantile
is within 0.5% of a true sample value and memory stays bounded (a few thousand bins
cover 1 ns to hours). The method in use is reported with every result.
"""

from __future__ import annotations

import math
from array import array

import numpy as np

DEFAULT_EXACT_LIMIT = 2_000_000
_LOG_BASE = math.log(1.01)


class PeriodSketch:
    """Collect positive integer periods (ns) and answer quantile/threshold queries."""

    def __init__(self, exact_limit: int = DEFAULT_EXACT_LIMIT) -> None:
        if exact_limit < 1:
            raise ValueError("exact_limit must be >= 1")
        self.exact_limit = exact_limit
        self._values: array | None = array("q")
        self._bins: dict[int, int] = {}
        self.count = 0

    @property
    def method(self) -> str:
        """``"exact"`` or ``"log_histogram_1pct"``."""
        return "exact" if self._values is not None else "log_histogram_1pct"

    @staticmethod
    def _bin(v: int) -> int:
        return math.floor(math.log(v) / _LOG_BASE)

    def add(self, v: int) -> None:
        """Add one positive period."""
        if v <= 0:
            raise ValueError("periods must be positive")
        self.count += 1
        if self._values is not None:
            self._values.append(v)
            if len(self._values) > self.exact_limit:
                for x in self._values:
                    b = self._bin(x)
                    self._bins[b] = self._bins.get(b, 0) + 1
                self._values = None
            return
        b = self._bin(v)
        self._bins[b] = self._bins.get(b, 0) + 1

    def quantiles(self, qs: tuple[float, ...]) -> tuple[float | None, ...]:
        """Quantiles in ns for ``qs`` in [0, 1] (linear interpolation when exact)."""
        if self.count == 0:
            return tuple(None for _ in qs)
        if self._values is not None:
            arr = np.frombuffer(self._values, dtype=np.int64)
            return tuple(float(x) for x in np.quantile(arr, qs))
        items = sorted(self._bins.items())
        out = []
        for q in qs:
            rank = q * (self.count - 1)
            seen = 0
            for b, c in items:
                seen += c
                if seen > rank:
                    out.append(math.exp((b + 0.5) * _LOG_BASE))  # geometric bin centre
                    break
        return tuple(out)

    def count_above(self, threshold: float) -> int:
        """Number of periods strictly greater than ``threshold`` (approximate in histogram
        mode: a bin counts when its centre is above the threshold)."""
        if self._values is not None:
            arr = np.frombuffer(self._values, dtype=np.int64)
            return int(np.count_nonzero(arr > threshold))
        return sum(c for b, c in self._bins.items() if math.exp((b + 0.5) * _LOG_BASE) > threshold)
