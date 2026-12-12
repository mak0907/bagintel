"""Streaming statistics for one timestamp series (log time or header time) of one topic.

Definitions (all in integer nanoseconds):

* delta  = t[i] - t[i-1] in the order messages are read (log-time order);
* period = a positive delta. Zero deltas are *duplicates*, negative deltas are
  *backward* steps; both are counted and excluded from period statistics;
* mean/median rate = 1 / mean / median period;
* average rate over span = (count - 1) / (max - min): an average, not a publication rate;
* gap = a period above the gap threshold (absolute, or a multiple of the median period).
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

from bagintel.analysis.quantiles import DEFAULT_EXACT_LIMIT, PeriodSketch

NS_PER_S = 1_000_000_000


@dataclass(frozen=True)
class Gap:
    """A period longer than the gap threshold."""

    start_ns: int
    end_ns: int
    duration_ns: int


@dataclass(frozen=True)
class TimestampStats:
    """Final statistics for one timestamp series."""

    source: str  # "log_time" | "header_time"
    order: str  # how deltas were taken
    count: int
    first_ns: int | None
    last_ns: int | None
    min_ns: int | None
    max_ns: int | None
    span_ns: int | None  # max - min
    period_count: int
    mean_period_ns: float | None
    median_period_ns: float | None
    std_period_ns: float | None  # population standard deviation
    min_period_ns: int | None
    max_period_ns: int | None
    p95_period_ns: float | None
    p99_period_ns: float | None
    mean_rate_hz: float | None
    median_rate_hz: float | None
    average_rate_over_span_hz: float | None
    duplicate_count: int
    backward_count: int
    largest_backward_ns: int | None
    gap_threshold_ns: float | None
    gap_threshold_basis: str | None
    gap_count: int
    largest_gaps: tuple[Gap, ...]
    quantile_method: str


@dataclass(frozen=True)
class GapRule:
    """Gap threshold: ``absolute_ns`` if set, else ``factor`` x median period."""

    absolute_ns: int | None = None
    factor: float | None = 3.0

    def threshold(self, median_ns: float | None) -> tuple[float | None, str | None]:
        if self.absolute_ns is not None:
            return float(self.absolute_ns), "absolute"
        if self.factor is not None and median_ns is not None:
            return self.factor * median_ns, f"{self.factor:g} x median period"
        return None, None


class TimestampAccumulator:
    """Bounded-memory accumulator. Feed integer ns timestamps with :meth:`add`."""

    def __init__(self, source: str, order: str, *, exact_limit: int = DEFAULT_EXACT_LIMIT,
                 top_gaps: int = 10) -> None:
        self.source = source
        self.order = order
        self.top_gaps = top_gaps
        self.count = 0
        self.first: int | None = None
        self.prev: int | None = None
        self.min: int | None = None
        self.max: int | None = None
        self.dup = 0
        self.back = 0
        self.largest_back: int | None = None
        self.sum = 0  # exact integer sums -> exact mean/std
        self.sumsq = 0
        self.pmin: int | None = None
        self.pmax: int | None = None
        self.sketch = PeriodSketch(exact_limit)
        self._top: list[tuple[int, int, int]] = []  # min-heap of (delta, start, end)

    def add(self, t: int) -> None:
        """Add the next timestamp (integer ns)."""
        self.count += 1
        if self.first is None:
            self.first = self.min = self.max = t
        else:
            assert self.prev is not None and self.min is not None and self.max is not None
            d = t - self.prev
            if d == 0:
                self.dup += 1
            elif d < 0:
                self.back += 1
                self.largest_back = max(self.largest_back or 0, -d)
            else:
                self.sum += d
                self.sumsq += d * d
                self.pmin = d if self.pmin is None else min(self.pmin, d)
                self.pmax = d if self.pmax is None else max(self.pmax, d)
                self.sketch.add(d)
                item = (d, self.prev, t)
                if len(self._top) < self.top_gaps:
                    heapq.heappush(self._top, item)
                elif d > self._top[0][0]:
                    heapq.heapreplace(self._top, item)
            self.min = min(self.min, t)
            self.max = max(self.max, t)
        self.prev = t

    def finalize(self, rule: GapRule) -> TimestampStats:
        """Compute final statistics using ``rule`` for gaps."""
        n = self.sketch.count
        mean = self.sum / n if n else None
        std = math.sqrt(n * self.sumsq - self.sum * self.sum) / n if n else None
        p50, p95, p99 = self.sketch.quantiles((0.5, 0.95, 0.99))
        threshold, basis = rule.threshold(p50)
        gaps = 0 if threshold is None else self.sketch.count_above(threshold)
        largest = tuple(
            Gap(s, e, d) for d, s, e in sorted(self._top, reverse=True)
            if threshold is not None and d > threshold
        )
        span = None if self.min is None or self.max is None else self.max - self.min
        return TimestampStats(
            source=self.source,
            order=self.order,
            count=self.count,
            first_ns=self.first,
            last_ns=self.prev,
            min_ns=self.min,
            max_ns=self.max,
            span_ns=span,
            period_count=n,
            mean_period_ns=mean,
            median_period_ns=p50,
            std_period_ns=std,
            min_period_ns=self.pmin,
            max_period_ns=self.pmax,
            p95_period_ns=p95,
            p99_period_ns=p99,
            mean_rate_hz=NS_PER_S / mean if mean else None,
            median_rate_hz=NS_PER_S / p50 if p50 else None,
            average_rate_over_span_hz=(self.count - 1) * NS_PER_S / span if span else None,
            duplicate_count=self.dup,
            backward_count=self.back,
            largest_backward_ns=self.largest_back,
            gap_threshold_ns=threshold,
            gap_threshold_basis=basis,
            gap_count=gaps,
            largest_gaps=largest,
            quantile_method=self.sketch.method,
        )
