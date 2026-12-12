"""``rates`` service: one streaming pass computing per-topic rate and timestamp quality."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bagintel import __version__
from bagintel.analysis.timestamps import GapRule
from bagintel.analysis.topic_stats import RatesAnalyzer, RatesConfig, TopicRates
from bagintel.core.errors import InvalidInputError
from bagintel.core.logging import get_logger
from bagintel.core.models import Issue
from bagintel.inventory.scanner import open_bag

log = get_logger("rates")

ProgressFn = Callable[[int, int | None], None]  # (messages done, total or None)


@dataclass(frozen=True)
class RatesReport:
    """Result of ``analyze_rates``."""

    input_path: Path
    display_name: str
    tool_version: str
    generated_at: str
    config: dict
    bag_start_ns: int | None
    window_start_ns: int | None  # inclusive, log time
    window_end_ns: int | None  # exclusive, log time
    messages_scanned: int
    elapsed_s: float
    topics: tuple[TopicRates, ...]
    issues: tuple[Issue, ...] = field(default=())


def to_ns(value: str | float, what: str, unit_ns: int = 1_000_000_000) -> int:
    """Parse a decimal number of ``unit_ns`` units exactly (via Decimal) into integer ns."""
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:
        raise InvalidInputError(f"{what} must be a number of seconds, got {value!r}.") from exc
    if not d.is_finite():
        raise InvalidInputError(f"{what} must be finite, got {value!r}.")
    return int(d * unit_ns)


def analyze_rates(
    path: Path | str,
    *,
    topics: set[str] | None = None,
    log_time: bool = True,
    header_time: bool = True,
    gap_ms: str | float | None = None,
    gap_factor: float | None = 3.0,
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    exact_limit: int | None = None,
    progress: ProgressFn | None = None,
) -> RatesReport:
    """Scan a bag once and compute rate/timestamp statistics per topic.

    Args:
        topics: Restrict to these topics (default: all).
        log_time / header_time: Which timestamp series to analyze.
        gap_ms: Absolute gap threshold in ms; overrides ``gap_factor``.
        gap_factor: Gap threshold as a multiple of each series' median period.
        start_s / end_s: Window in seconds relative to the bag start (log time).
        exact_limit: Periods kept exactly per series before switching to the histogram.
        progress: Called with (messages done, expected total) during the scan.
    """
    if not (log_time or header_time):
        raise InvalidInputError("Select at least one timestamp source.")
    if gap_factor is not None and gap_factor <= 0:
        raise InvalidInputError("--gap-factor must be positive.")
    gap_ns = None if gap_ms is None else to_ns(gap_ms, "--gap-ms", 1_000_000)
    if gap_ns is not None and gap_ns <= 0:
        raise InvalidInputError("--gap-ms must be positive.")
    cfg_kwargs = {} if exact_limit is None else {"exact_limit": exact_limit}
    config = RatesConfig(log_time=log_time, header_time=header_time,
                         gap_rule=GapRule(absolute_ns=gap_ns, factor=gap_factor), **cfg_kwargs)

    t0 = time.perf_counter()
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        bag_start = summary.start_time_ns
        w_start = w_end = None
        if start_s is not None or end_s is not None:
            if bag_start is None:
                raise InvalidInputError("The bag has no messages; --start/--end cannot apply.")
            if start_s is not None:
                w_start = bag_start + to_ns(start_s, "--start")
            if end_s is not None:
                w_end = bag_start + to_ns(end_s, "--end")
            if w_start is not None and w_end is not None and w_end <= w_start:
                raise InvalidInputError("--end must be after --start.")
        selected = [t for t in summary.topics if topics is None or t.name in topics]
        types = {t.name: t.message_type for t in selected}
        total = sum(t.message_count or 0 for t in selected) if w_start is None and w_end is None \
            else None
        analyzer = RatesAnalyzer(config, types)
        n = 0
        for rec in reader.iter_records(topics=topics, start_ns=w_start, end_ns=w_end):
            analyzer.add(rec, reader.header_stamp(rec) if header_time else None)
            n += 1
            if progress and n % 5000 == 0:
                progress(n, total)
        if progress:
            progress(n, total)
    results, issues = analyzer.finalize()
    elapsed = time.perf_counter() - t0
    log.info("rates done", extra={"ctx": {"input_path": summary.input_path, "messages": n,
                                           "elapsed_s": f"{elapsed:.2f}"}})
    return RatesReport(
        input_path=summary.input_path,
        display_name=summary.display_name,
        tool_version=__version__,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        config={
            "log_time": log_time,
            "header_time": header_time,
            "gap_threshold_ms": None if gap_ns is None else gap_ns / 1e6,
            "gap_factor": None if gap_ns is not None else gap_factor,
            "exact_quantile_limit": config.exact_limit,
            "topics": sorted(topics) if topics else None,
            "start_s": None if start_s is None else str(start_s),
            "end_s": None if end_s is None else str(end_s),
            "type_profile": summary.type_profile.name,
        },
        bag_start_ns=bag_start,
        window_start_ns=w_start,
        window_end_ns=w_end,
        messages_scanned=n,
        elapsed_s=round(elapsed, 3),
        topics=results,
        issues=summary.issues + issues,
    )
