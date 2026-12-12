from __future__ import annotations

import numpy as np
import pytest

from bagintel.analysis.synchronization import (
    histogram,
    match_nearest,
    match_one_to_one,
    offset_stats,
    resolve_sources,
    summarize_pair,
)
from bagintel.core.errors import InvalidInputError


def a(*xs: int) -> np.ndarray:
    return np.array(xs, dtype=np.int64)


def test_nearest_basic_tolerance_boundary_inclusive() -> None:
    m = match_nearest(a(0, 100, 200), a(10, 120, 300), 20)
    assert m.ref_idx.tolist() == [0, 1] and m.tgt_idx.tolist() == [0, 1]
    assert m.offsets_ns.tolist() == [10, 20]  # 20 == tolerance -> matched
    m = match_nearest(a(0, 100, 200), a(10, 121, 300), 20)
    assert m.ref_idx.tolist() == [0]


def test_nearest_tie_goes_to_earlier_target_and_reuse() -> None:
    m = match_nearest(a(100), a(90, 110), 50)
    assert m.tgt_idx.tolist() == [0] and m.offsets_ns.tolist() == [-10]
    m = match_nearest(a(0, 10, 20), a(11), 15)
    assert m.tgt_idx.tolist() == [0, 0, 0]


def test_nearest_edges_and_empty() -> None:
    m = match_nearest(a(-100, 1000), a(0, 10), 2000)
    assert m.tgt_idx.tolist() == [0, 1]
    assert match_nearest(a(), a(1), 5).ref_idx.size == 0
    assert match_nearest(a(1), a(), 5).ref_idx.size == 0


def test_one_to_one_prefers_smallest_offset() -> None:
    # target 11 is nearest to ref 10 (1) and ref 15 (4): only ref 10 gets it.
    m = match_one_to_one(a(10, 15), a(11, 30), 20)
    assert list(zip(m.ref_idx.tolist(), m.tgt_idx.tolist(), strict=True)) == [(0, 0), (1, 1)]
    assert m.offsets_ns.tolist() == [1, 15]
    m = match_one_to_one(a(0, 10, 20), a(11), 15)
    assert m.ref_idx.tolist() == [1] and m.offsets_ns.tolist() == [1]


def test_one_to_one_never_reuses_and_is_deterministic() -> None:
    rng = np.random.default_rng(3)
    ref = np.sort(rng.integers(0, 10_000, 300)).astype(np.int64)
    tgt = np.sort(rng.integers(0, 10_000, 200)).astype(np.int64)
    m1 = match_one_to_one(ref, tgt, 40)
    m2 = match_one_to_one(ref, tgt, 40)
    assert np.array_equal(m1.tgt_idx, m2.tgt_idx)
    assert len(set(m1.tgt_idx.tolist())) == m1.tgt_idx.size
    assert len(set(m1.ref_idx.tolist())) == m1.ref_idx.size
    assert np.all(np.abs(m1.offsets_ns) <= 40)
    assert np.array_equal(m1.offsets_ns, tgt[m1.tgt_idx] - ref[m1.ref_idx])


def test_offset_stats_and_histogram() -> None:
    s = offset_stats(a(-7, 5, 5, -7))
    assert (s.count, s.abs_median_ns, s.abs_mean_ns, s.abs_max_ns) == (4, 6.0, 6.0, 7)
    assert (s.signed_mean_ns, s.signed_min_ns, s.signed_max_ns) == (-1.0, -7, 5)
    assert offset_stats(a()).abs_mean_ns is None
    h = histogram(a(-10, 0, 9, 10), 10, bins=4)
    assert h.bin_edges_ns == (-10, -5, 0, 5, 10) and h.counts == (1, 0, 1, 2)


def test_summarize_pair_counts() -> None:
    p, _ = summarize_pair("/r", "/t", "header_time", "header_time",
                          a(0, 10, 20), a(11), 15, one_to_one=False)
    assert (p.matched, p.unmatched_reference, p.unmatched_target, p.reused_targets) == (
        3, 0, 0, 1)
    assert p.match_ratio == 3.0 and p.overlap_start_ns == 11 and not p.mixed_sources
    p, _ = summarize_pair("/r", "/t", "header_time", "log_time", a(0), a(100), 5, False)
    assert p.mixed_sources and p.overlap_start_ns is None and p.matched == 0


@pytest.mark.parametrize(("req", "allow", "expected", "fallback"), [
    ("log", False, {"/a": "log_time", "/b": "log_time"}, []),
    ("header", True, {"/a": "header_time", "/b": "log_time"}, ["/b"]),
    ("auto", True, {"/a": "header_time", "/b": "log_time"}, ["/b"]),
])
def test_resolve_sources(req, allow, expected, fallback) -> None:
    assert resolve_sources(req, {"/a": True, "/b": False}, allow) == (expected, fallback)


def test_resolve_sources_refuses_silent_mixing() -> None:
    for req in ("header", "auto"):
        with pytest.raises(InvalidInputError) as ei:
            resolve_sources(req, {"/a": True, "/b": False}, False)
        assert "--allow-mixed" in ei.value.hint
    assert resolve_sources("auto", {"/a": False, "/b": False}, False) == (
        {"/a": "log_time", "/b": "log_time"}, ["/a", "/b"])
    with pytest.raises(InvalidInputError):
        resolve_sources("header", {"/a": False}, False)
