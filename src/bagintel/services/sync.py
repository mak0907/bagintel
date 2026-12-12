"""``sync`` service: timestamp alignment of target topics against a reference topic.

Memory: the timestamps of the selected topics are held in memory (8 bytes per message
and source), e.g. ~16 MB for one million messages. Use --start/--end for longer windows.
"""

from __future__ import annotations

import time
from array import array
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from bagintel import __version__
from bagintel.analysis.synchronization import (
    ALGORITHM,
    PairSync,
    pair_issues,
    resolve_sources,
    summarize_pair,
)
from bagintel.core.errors import InvalidInputError
from bagintel.core.models import HeaderStatus, Issue, Severity
from bagintel.inventory.scanner import open_bag
from bagintel.services.rates import to_ns

ProgressFn = Callable[[int, int | None], None]
DISCLAIMER = ("Offsets compare recorded timestamps. They show how closely the stored "
              "timestamps align, not how accurately the sensors were synchronized.")


@dataclass(frozen=True)
class TopicTimeSource:
    """Which timestamps were used for a topic."""

    topic: str
    message_type: str
    source: str  # "header_time" | "log_time"
    fallback: bool  # log time used because header time was unavailable
    messages: int
    used_stamps: int
    excluded_stamps: dict[str, int]  # header status -> count (zero/unreadable/no header)
    out_of_order_steps: int  # backward steps before sorting (header time only)


@dataclass(frozen=True)
class SyncReport:
    input_path: Path
    display_name: str
    tool_version: str
    generated_at: str
    config: dict
    note: str
    bag_start_ns: int | None
    messages_scanned: int
    elapsed_s: float
    sources: tuple[TopicTimeSource, ...]
    pairs: tuple[PairSync, ...]
    issues: tuple[Issue, ...]
    plots: tuple[dict[str, Any], ...] = field(default=(), metadata={"json": False}, repr=False)


def analyze_sync(
    path: Path | str,
    *,
    reference: str,
    targets: list[str],
    timestamp_source: str = "header",
    tolerance_ms: str | float = "20",
    one_to_one: bool = False,
    allow_mixed: bool = False,
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    progress: ProgressFn | None = None,
) -> SyncReport:
    """Align each target topic's timestamps with the reference topic's.

    Raises:
        InvalidInputError: Bad topics/options, or mixed time sources without ``allow_mixed``.
    """
    targets = list(dict.fromkeys(targets))
    if not targets:
        raise InvalidInputError("Give at least one target topic with --topics.")
    if reference in targets:
        raise InvalidInputError(f"The reference {reference} is also listed as a target.")
    tol = to_ns(tolerance_ms, "--tolerance-ms", 1_000_000)
    if tol <= 0:
        raise InvalidInputError("--tolerance-ms must be positive.")
    selected = [reference, *targets]
    need_header = timestamp_source != "log"

    t0 = time.perf_counter()
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        start = summary.start_time_ns
        w_start = w_end = None
        if start_s is not None or end_s is not None:
            if start is None:
                raise InvalidInputError("The bag has no messages; --start/--end cannot apply.")
            w_start = None if start_s is None else start + to_ns(start_s, "--start")
            w_end = None if end_s is None else start + to_ns(end_s, "--end")
            if w_start is not None and w_end is not None and w_end <= w_start:
                raise InvalidInputError("--end must be after --start.")
        types = {t.name: t.message_type for t in summary.topics}
        logs = {t: array("q") for t in selected}
        hdrs = {t: array("q") for t in selected}
        status: dict[str, Counter[str]] = {t: Counter() for t in selected}
        n = 0
        total = sum((summary.topic(t).message_count or 0) for t in selected
                    if summary.topic(t)) if w_start is None and w_end is None else None
        for rec in reader.iter_records(topics=set(selected), start_ns=w_start, end_ns=w_end):
            logs[rec.topic].append(rec.log_time_ns)
            if need_header:
                h = reader.header_stamp(rec)
                status[rec.topic][h.status.value] += 1
                if h.status is HeaderStatus.OK and h.stamp_ns is not None:
                    hdrs[rec.topic].append(h.stamp_ns)
            n += 1
            if progress and n % 5000 == 0:
                progress(n, total)
        if progress:
            progress(n, total)

    issues: list[Issue] = []
    if not logs[reference]:
        raise InvalidInputError(f"The reference {reference} has no messages in the selected "
                                "range.")
    empty = [t for t in targets if not logs[t]]
    for t in empty:
        issues.append(Issue(Severity.WARNING, "no_messages",
                            "Target has no messages in the selected range; nothing to match.", t))
    has_header = {t: len(hdrs[t]) > 0 for t in selected if t not in empty}
    sources, fallbacks = resolve_sources(timestamp_source, has_header, allow_mixed)
    for t in empty:  # no timestamps either way; label with the requested kind
        sources[t] = "log_time" if timestamp_source == "log" else "header_time"

    series: dict[str, np.ndarray] = {}
    src_info = []
    for t in selected:
        use_hdr = sources[t] == "header_time"
        arr = np.frombuffer(hdrs[t] if use_hdr else logs[t], dtype=np.int64).copy()
        backward = int(np.count_nonzero(np.diff(arr) < 0)) if use_hdr else 0
        arr.sort(kind="stable")
        series[t] = arr
        excluded = {k: v for k, v in sorted(status[t].items()) if k != HeaderStatus.OK.value} \
            if use_hdr else {}
        src_info.append(TopicTimeSource(t, types.get(t, ""), sources[t], t in fallbacks,
                                        len(logs[t]), int(arr.size), excluded, backward))
        if use_hdr and sum(excluded.values()):
            issues.append(Issue(Severity.WARNING, "header_stamps_excluded",
                                f"{sum(excluded.values())} message(s) without a usable header "
                                f"stamp are left out ({', '.join(excluded)}).", t))
        if backward:
            issues.append(Issue(Severity.INFO, "header_time_sorted",
                                f"Header time went backward {backward} time(s); timestamps were "
                                "sorted before matching.", t))
    for t in fallbacks:
        issues.append(Issue(Severity.WARNING, "log_time_fallback",
                            "No usable header time: log time is used for this topic "
                            "(allowed by --allow-mixed).", t))

    pairs, plots = [], []
    for tgt in targets:
        pair, m = summarize_pair(reference, tgt, sources[reference], sources[tgt],
                                 series[reference], series[tgt], tol, one_to_one)
        pairs.append(pair)
        issues.extend(pair_issues(pair, tol))
        plots.append({"reference": reference, "target": tgt,
                      "ref_time_ns": series[reference][m.ref_idx],
                      "offsets_ns": m.offsets_ns, "tolerance_ns": tol})

    return SyncReport(
        input_path=summary.input_path,
        display_name=summary.display_name,
        tool_version=__version__,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        config={"reference": reference, "targets": targets,
                "timestamp_source": timestamp_source, "allow_mixed": allow_mixed,
                "tolerance_ns": tol, "one_to_one": one_to_one,
                "algorithm": ALGORITHM[one_to_one],
                "offset_sign": "target - reference (positive: target stamped later)",
                "start_s": None if start_s is None else str(start_s),
                "end_s": None if end_s is None else str(end_s)},
        note=DISCLAIMER,
        bag_start_ns=start,
        messages_scanned=n,
        elapsed_s=round(time.perf_counter() - t0, 3),
        sources=tuple(src_info),
        pairs=tuple(pairs),
        issues=tuple(issues),
        plots=tuple(plots),
    )
