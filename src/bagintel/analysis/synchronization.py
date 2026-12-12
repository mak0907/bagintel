"""Timestamp alignment between a reference topic and target topics.

This is a *recorded timestamp* alignment diagnostic. It shows how close the stored
timestamps of two topics are, not how well the sensors were physically synchronized.

Algorithm (all integer nanoseconds, both series sorted ascending):

* **nearest**: for every reference timestamp ``r`` the nearest target timestamp ``t``
  is found by binary search (ties go to the earlier target). The pair is *matched* when
  ``|t - r| <= tolerance``. A target may be matched to several references (``reused``).
* **one-to-one**: all candidate pairs with ``|t - r| <= tolerance`` are taken greedily in
  order of increasing ``|t - r|`` (then reference index, then target index); a pair is
  kept only if neither side is already used.

Offsets are signed ``target - reference``: positive means the target is stamped later.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bagintel.core.errors import InvalidInputError
from bagintel.core.models import Issue, Severity

MAX_CANDIDATE_PAIRS = 50_000_000
HISTOGRAM_BINS = 40

ALGORITHM = {
    False: "nearest neighbour by binary search on sorted timestamps; ties -> earlier target; "
           "a target may serve several references",
    True: "one-to-one: candidate pairs within tolerance taken greedily by increasing |offset| "
          "(ties by reference, then target order)",
}


@dataclass(frozen=True)
class MatchResult:
    """Matched index pairs and signed offsets (target - reference), sorted by reference."""

    ref_idx: np.ndarray
    tgt_idx: np.ndarray
    offsets_ns: np.ndarray


def match_nearest(ref: np.ndarray, tgt: np.ndarray, tol_ns: int) -> MatchResult:
    """Nearest-neighbour matching (see module docstring). Inputs must be sorted int64."""
    if ref.size == 0 or tgt.size == 0:
        e = np.empty(0, dtype=np.int64)
        return MatchResult(e, e, e)
    pos = np.searchsorted(tgt, ref, side="left")
    left = np.clip(pos - 1, 0, tgt.size - 1)
    right = np.clip(pos, 0, tgt.size - 1)
    d_left = np.abs(ref - tgt[left])
    d_right = np.abs(tgt[right] - ref)
    nearest = np.where(d_right < d_left, right, left)  # ties -> left (earlier)
    off = tgt[nearest] - ref
    ok = np.abs(off) <= tol_ns
    idx = np.nonzero(ok)[0]
    return MatchResult(idx.astype(np.int64), nearest[ok].astype(np.int64), off[ok])


def match_one_to_one(ref: np.ndarray, tgt: np.ndarray, tol_ns: int) -> MatchResult:
    """Greedy one-to-one matching (see module docstring). Inputs must be sorted int64."""
    e = np.empty(0, dtype=np.int64)
    if ref.size == 0 or tgt.size == 0:
        return MatchResult(e, e, e)
    lo = np.searchsorted(tgt, ref - tol_ns, side="left")
    hi = np.searchsorted(tgt, ref + tol_ns, side="right")
    counts = hi - lo
    total = int(counts.sum())
    if total == 0:
        return MatchResult(e, e, e)
    if total > MAX_CANDIDATE_PAIRS:
        raise InvalidInputError(
            f"One-to-one matching would compare {total:,} candidate pairs.",
            hint="Use a smaller --tolerance-ms, a --start/--end window, or nearest matching.")
    r_idx = np.repeat(np.arange(ref.size), counts)
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    t_idx = np.arange(total) - starts + np.repeat(lo, counts)
    off = tgt[t_idx] - ref[r_idx]
    order = np.lexsort((t_idx, r_idx, np.abs(off)))
    used_r = np.zeros(ref.size, dtype=bool)
    used_t = np.zeros(tgt.size, dtype=bool)
    keep = []
    for k in order.tolist():
        r, t = r_idx[k], t_idx[k]
        if not used_r[r] and not used_t[t]:
            used_r[r] = used_t[t] = True
            keep.append(k)
    sel = np.array(sorted(keep, key=lambda k: r_idx[k]), dtype=np.int64)
    return MatchResult(r_idx[sel], t_idx[sel], off[sel])


@dataclass(frozen=True)
class OffsetStats:
    """Statistics of matched offsets (ns). ``abs_*`` use |offset|, ``signed_*`` keep sign."""

    count: int
    abs_mean_ns: float | None
    abs_median_ns: float | None
    abs_p95_ns: float | None
    abs_max_ns: int | None
    signed_mean_ns: float | None
    signed_median_ns: float | None
    signed_min_ns: int | None
    signed_max_ns: int | None


def offset_stats(off: np.ndarray) -> OffsetStats:
    if off.size == 0:
        return OffsetStats(0, None, None, None, None, None, None, None, None)
    a = np.abs(off)
    return OffsetStats(
        count=int(off.size),
        abs_mean_ns=float(a.mean()),
        abs_median_ns=float(np.median(a)),
        abs_p95_ns=float(np.quantile(a, 0.95)),
        abs_max_ns=int(a.max()),
        signed_mean_ns=float(off.mean()),
        signed_median_ns=float(np.median(off)),
        signed_min_ns=int(off.min()),
        signed_max_ns=int(off.max()),
    )


@dataclass(frozen=True)
class Histogram:
    """Signed offsets (matched pairs) in equal bins over [-tolerance, +tolerance]."""

    bin_edges_ns: tuple[int, ...]
    counts: tuple[int, ...]


def histogram(off: np.ndarray, tol_ns: int, bins: int = HISTOGRAM_BINS) -> Histogram:
    edges = np.linspace(-tol_ns, tol_ns, bins + 1)
    counts, _ = np.histogram(off, bins=edges)
    return Histogram(tuple(round(float(x)) for x in edges), tuple(int(c) for c in counts))


@dataclass(frozen=True)
class PairSync:
    """Alignment of one target topic against the reference topic."""

    reference: str
    target: str
    reference_source: str  # "header_time" | "log_time"
    target_source: str
    mixed_sources: bool
    reference_count: int
    target_count: int
    matched: int
    unmatched_reference: int
    unmatched_target: int
    reused_targets: int  # targets matched to more than one reference (nearest mode)
    match_ratio: float | None  # matched / min(reference_count, target_count)
    overlap_start_ns: int | None
    overlap_end_ns: int | None
    offsets: OffsetStats
    histogram: Histogram


def summarize_pair(ref_topic: str, tgt_topic: str, ref_src: str, tgt_src: str,
                   ref: np.ndarray, tgt: np.ndarray, tol_ns: int,
                   one_to_one: bool) -> tuple[PairSync, MatchResult]:
    """Match two sorted series and summarize."""
    m = match_one_to_one(ref, tgt, tol_ns) if one_to_one else match_nearest(ref, tgt, tol_ns)
    used, per_target = np.unique(m.tgt_idx, return_counts=True)
    smaller = min(ref.size, tgt.size)
    overlap = (None, None)
    if ref.size and tgt.size:
        lo, hi = max(int(ref[0]), int(tgt[0])), min(int(ref[-1]), int(tgt[-1]))
        overlap = (lo, hi) if lo <= hi else (None, None)
    pair = PairSync(
        reference=ref_topic, target=tgt_topic, reference_source=ref_src, target_source=tgt_src,
        mixed_sources=ref_src != tgt_src, reference_count=int(ref.size),
        target_count=int(tgt.size), matched=int(m.ref_idx.size),
        unmatched_reference=int(ref.size - m.ref_idx.size),
        unmatched_target=int(tgt.size - used.size),
        reused_targets=int(np.count_nonzero(per_target > 1)),
        match_ratio=m.ref_idx.size / smaller if smaller else None,
        overlap_start_ns=overlap[0], overlap_end_ns=overlap[1],
        offsets=offset_stats(m.offsets_ns), histogram=histogram(m.offsets_ns, tol_ns))
    return pair, m


def resolve_sources(requested: str, has_header: dict[str, bool],
                    allow_mixed: bool) -> tuple[dict[str, str], list[str]]:
    """Choose ``header_time`` or ``log_time`` per topic.

    Args:
        requested: ``"header"``, ``"log"`` or ``"auto"``.
        has_header: topic -> whether it has usable header stamps.
        allow_mixed: explicit permission to compare header time with log time.

    Returns:
        (topic -> source, topics that fell back to log time)

    Raises:
        InvalidInputError: If sources would be mixed without ``allow_mixed``.
    """
    if requested == "log":
        return dict.fromkeys(has_header, "log_time"), []
    if requested not in ("header", "auto"):
        raise InvalidInputError(f"Unknown timestamp source {requested!r}.")
    without = sorted(t for t, h in has_header.items() if not h)
    with_hdr = [t for t, h in has_header.items() if h]
    mixed = bool(without) and (requested == "header" or bool(with_hdr))
    if mixed and not allow_mixed:
        raise InvalidInputError(
            f"No usable header time on {', '.join(without)}; comparing it against header "
            "time of other topics would mix clocks.",
            hint="Use --timestamp-source log for all topics, or pass --allow-mixed to "
                 "compare header time with log time anyway (reported as a fallback).")
    src = {t: ("header_time" if h else "log_time") for t, h in has_header.items()}
    return src, without


def pair_issues(p: PairSync, tol_ns: int) -> list[Issue]:
    """Observations worth flagging for one pair."""
    out: list[Issue] = []
    where = f"{p.reference} -> {p.target}"
    if p.mixed_sources:
        out.append(Issue(Severity.WARNING, "mixed_time_sources",
                         f"{where}: compares {p.reference_source} with {p.target_source}; the "
                         "offsets include any difference between the two clocks.", p.target))
    if p.overlap_start_ns is None and p.reference_count and p.target_count:
        out.append(Issue(Severity.WARNING, "no_time_overlap",
                         f"{where}: the two series do not overlap in time.", p.target))
    elif p.match_ratio is not None and p.match_ratio < 0.9:
        out.append(Issue(Severity.INFO, "partial_matching",
                         f"{where}: {p.matched} of {min(p.reference_count, p.target_count)} "
                         f"possible pairs within ±{tol_ns / 1e6:g} ms "
                         f"({100 * p.match_ratio:.1f}%).", p.target))
    med = p.offsets.signed_median_ns
    if p.matched >= 10 and med is not None and abs(med) > 0.5 * tol_ns:
        out.append(Issue(Severity.INFO, "systematic_offset",
                         f"{where}: median signed offset {med / 1e6:+.3f} ms is more than half "
                         "the tolerance; the target is consistently "
                         f"{'later' if med > 0 else 'earlier'}.", p.target))
    return out
