"""Per-topic rate and timestamp-quality analysis over a stream of records.

Log time and header time are analyzed as two independent series and never mixed.
Consumes ``MessageRecord``/``HeaderStamp`` only, so it is independent of the parser.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from bagintel.analysis.quantiles import DEFAULT_EXACT_LIMIT
from bagintel.analysis.timestamps import GapRule, TimestampAccumulator, TimestampStats
from bagintel.core.models import (
    HeaderStamp,
    HeaderStatus,
    Issue,
    MessageRecord,
    Severity,
)

LOG_ORDER = "log-time order as returned by the reader (sorted by log time)"
HEADER_ORDER = "log-time order (header stamps are not re-sorted)"


@dataclass(frozen=True)
class RatesConfig:
    """Options for rate analysis."""

    log_time: bool = True
    header_time: bool = True
    gap_rule: GapRule = field(default_factory=GapRule)
    exact_limit: int = DEFAULT_EXACT_LIMIT
    top_gaps: int = 10


@dataclass(frozen=True)
class TopicRates:
    """Rate results for one topic."""

    topic: str
    message_type: str
    message_count: int
    log_time: TimestampStats | None
    header_time: TimestampStats | None
    header_status_counts: dict[str, int]  # HeaderStatus value -> messages
    header_error_example: str | None = None


class RatesAnalyzer:
    """Feed every scanned message with :meth:`add`, then call :meth:`finalize`."""

    def __init__(self, config: RatesConfig, topic_types: dict[str, str]) -> None:
        self.config = config
        self._types = dict(topic_types)
        self._counts: Counter[str] = Counter()
        self._log: dict[str, TimestampAccumulator] = {}
        self._hdr: dict[str, TimestampAccumulator] = {}
        self._hstatus: dict[str, Counter[str]] = {}
        self._herr: dict[str, str] = {}

    def _acc(self, store: dict[str, TimestampAccumulator], topic: str, source: str,
             order: str) -> TimestampAccumulator:
        acc = store.get(topic)
        if acc is None:
            acc = store[topic] = TimestampAccumulator(
                source, order, exact_limit=self.config.exact_limit,
                top_gaps=self.config.top_gaps)
        return acc

    def add(self, record: MessageRecord, header: HeaderStamp | None = None) -> None:
        """Add one message. ``header`` is required when header-time analysis is enabled."""
        topic = record.topic
        self._counts[topic] += 1
        self._types.setdefault(topic, record.message_type)
        if self.config.log_time:
            self._acc(self._log, topic, "log_time", LOG_ORDER).add(record.log_time_ns)
        if self.config.header_time:
            if header is None:
                raise ValueError("header stamp required when header_time is enabled")
            self._hstatus.setdefault(topic, Counter())[header.status.value] += 1
            if header.status is HeaderStatus.OK and header.stamp_ns is not None:
                self._acc(self._hdr, topic, "header_time", HEADER_ORDER).add(header.stamp_ns)
            elif header.error and topic not in self._herr:
                self._herr[topic] = header.error

    def finalize(self) -> tuple[tuple[TopicRates, ...], tuple[Issue, ...]]:
        """Compute statistics and the issues they reveal, sorted by topic name."""
        rule = self.config.gap_rule
        results = []
        issues: list[Issue] = []
        for topic in sorted(self._types):
            log = self._log[topic].finalize(rule) if topic in self._log else None
            hdr = self._hdr[topic].finalize(rule) if topic in self._hdr else None
            status = dict(sorted(self._hstatus.get(topic, Counter()).items()))
            results.append(TopicRates(topic, self._types[topic], self._counts[topic], log, hdr,
                                      status, self._herr.get(topic)))
            issues.extend(_issues(topic, self._counts[topic], log, hdr, status,
                                  self._herr.get(topic), self.config))
        return tuple(results), tuple(issues)


def _ms(ns: float | None) -> str:
    return "n/a" if ns is None else f"{ns / 1e6:.3f} ms"


def _series_issues(topic: str, s: TimestampStats, label: str) -> list[Issue]:
    out = []
    if s.backward_count:
        out.append(Issue(Severity.WARNING, f"{s.source}_backward",
                         f"{label} went backward {s.backward_count} time(s) "
                         f"(largest step back {_ms(s.largest_backward_ns)}).", topic))
    if s.duplicate_count:
        out.append(Issue(Severity.INFO, f"{s.source}_duplicate",
                         f"{s.duplicate_count} consecutive message(s) share the same {label}.",
                         topic))
    if s.gap_count:
        worst = s.largest_gaps[0] if s.largest_gaps else None
        detail = f"; largest {_ms(worst.duration_ns)}" if worst else ""
        out.append(Issue(Severity.WARNING, f"{s.source}_gap",
                         f"{s.gap_count} gap(s) in {label} above {_ms(s.gap_threshold_ns)} "
                         f"({s.gap_threshold_basis}){detail}.", topic))
    return out


def _issues(topic: str, count: int, log: TimestampStats | None, hdr: TimestampStats | None,
            status: dict[str, int], err: str | None, config: RatesConfig) -> list[Issue]:
    out: list[Issue] = []
    if count < 2:
        out.append(Issue(Severity.INFO, "too_few_messages",
                         f"{count} message(s) in the scanned range: no period statistics.",
                         topic))
    if log:
        out.extend(_series_issues(topic, log, "log time"))
    if config.header_time:
        if hdr:
            out.extend(_series_issues(topic, hdr, "header time"))
        if n := status.get(HeaderStatus.ZERO.value):
            out.append(Issue(Severity.WARNING, "header_zero_stamp",
                             f"{n} message(s) have header.stamp = 0 (header not filled in); "
                             "they are excluded from header-time statistics.", topic))
        failed = sum(status.get(s.value, 0)
                     for s in (HeaderStatus.SCHEMA_MISSING, HeaderStatus.DECODE_ERROR))
        if failed:
            out.append(Issue(Severity.WARNING, "header_unreadable",
                             f"Header time unavailable for {failed} message(s): {err}", topic))
    return out
