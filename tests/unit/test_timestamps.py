from __future__ import annotations

import math

import numpy as np
import pytest

from bagintel.analysis.quantiles import PeriodSketch
from bagintel.analysis.timestamps import GapRule, TimestampAccumulator

MS = 1_000_000


DEFAULT_RULE = GapRule()


def stats(ts, rule=DEFAULT_RULE, **kw):
    acc = TimestampAccumulator("log_time", "test", **kw)
    for t in ts:
        acc.add(t)
    return acc.finalize(rule)


def test_constant_rate_exact() -> None:
    s = stats([i * 100 * MS for i in range(11)])
    assert (s.count, s.period_count) == (11, 10)
    assert s.mean_period_ns == s.median_period_ns == 100 * MS
    assert s.std_period_ns == 0
    assert s.mean_rate_hz == s.median_rate_hz == 10.0
    assert s.average_rate_over_span_hz == 10.0
    assert (s.duplicate_count, s.backward_count, s.gap_count) == (0, 0, 0)
    assert s.quantile_method == "exact"


def test_duplicates_and_backward_are_counted_and_excluded() -> None:
    # deltas: +10, 0, +10, -5, +15  -> periods 10, 10, 15
    s = stats([0, 10, 10, 20, 15, 30])
    assert (s.duplicate_count, s.backward_count, s.largest_backward_ns) == (1, 1, 5)
    assert s.period_count == 3
    assert s.mean_period_ns == pytest.approx(35 / 3)
    assert (s.min_period_ns, s.max_period_ns) == (10, 15)
    assert (s.first_ns, s.last_ns, s.min_ns, s.max_ns, s.span_ns) == (0, 30, 0, 30, 30)


def test_timestamp_reset_is_a_backward_step() -> None:
    big = 1_700_000_000_000_000_000
    s = stats([big, big + 10 * MS, 5 * MS, 15 * MS])  # sim-time style reset to ~0
    assert s.backward_count == 1 and s.largest_backward_ns == big + 5 * MS
    assert s.period_count == 2 and s.median_period_ns == 10 * MS


def test_population_std_is_exact() -> None:
    ts = np.cumsum([0, 10, 20, 30, 40]).tolist()
    s = stats(ts)
    assert s.std_period_ns == pytest.approx(float(np.std([10, 20, 30, 40])))


def test_quantiles_match_numpy() -> None:
    periods = [5, 7, 7, 9, 12, 40, 41, 100]
    s = stats(np.cumsum([0, *periods]).tolist())
    exp = np.quantile(periods, [0.5, 0.95, 0.99])
    assert (s.median_period_ns, s.p95_period_ns, s.p99_period_ns) == tuple(exp)


def test_gap_factor_and_absolute_rules() -> None:
    ts = [0, 10, 20, 30, 100, 110]  # periods 10,10,10,70,10
    s = stats(ts, GapRule(factor=3.0))
    assert (s.gap_threshold_ns, s.gap_threshold_basis) == (30.0, "3 x median period")
    assert s.gap_count == 1
    assert [(g.start_ns, g.end_ns, g.duration_ns) for g in s.largest_gaps] == [(30, 100, 70)]
    s = stats(ts, GapRule(absolute_ns=5, factor=3.0))
    assert (s.gap_threshold_basis, s.gap_count) == ("absolute", 5)
    s = stats(ts, GapRule(absolute_ns=70))
    assert s.gap_count == 0  # strictly greater than the threshold


def test_tolerance_boundary_and_top_gaps_bounded() -> None:
    ts = [0]
    for d in [10] * 20 + [50, 60, 70, 80]:
        ts.append(ts[-1] + d)
    s = stats(ts, GapRule(factor=3.0), top_gaps=2)
    assert s.gap_count == 4
    assert [g.duration_ns for g in s.largest_gaps] == [80, 70]


def test_empty_and_single() -> None:
    s = stats([])
    assert s.count == 0 and s.median_period_ns is None and s.mean_rate_hz is None
    s = stats([42])
    assert (s.count, s.period_count, s.span_ns, s.first_ns) == (1, 0, 0, 42)
    assert s.average_rate_over_span_hz is None and s.gap_threshold_ns is None


def test_sketch_switches_to_histogram_within_1pct() -> None:
    rng = np.random.default_rng(0)
    values = rng.integers(1_000_000, 50_000_000, size=5000)
    sk = PeriodSketch(exact_limit=100)
    for v in values:
        sk.add(int(v))
    assert sk.method == "log_histogram_1pct" and sk.count == 5000
    for q, got in zip((0.5, 0.95, 0.99), sk.quantiles((0.5, 0.95, 0.99)), strict=True):
        true = float(np.quantile(values, q))
        assert abs(got - true) / true < 0.01
    above = sk.count_above(25_000_000)
    assert abs(above - int(np.count_nonzero(values > 25_000_000))) < 100


def test_sketch_rejects_non_positive() -> None:
    with pytest.raises(ValueError):
        PeriodSketch().add(0)
    with pytest.raises(ValueError):
        PeriodSketch(exact_limit=0)


def test_accumulator_with_histogram_mode_reports_method() -> None:
    s = stats([i * 10 for i in range(50)], exact_limit=10)
    assert s.quantile_method == "log_histogram_1pct"
    assert math.isclose(s.median_period_ns, 10, rel_tol=0.01)
    assert s.mean_period_ns == 10  # mean/std stay exact in histogram mode
