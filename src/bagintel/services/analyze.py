"""``analyze`` service: one decoding pass with data-quality and sensor analysis."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bagintel import __version__
from bagintel.analysis.quality import QualityAccumulator, TopicQuality
from bagintel.analysis.sensors import (
    ANALYZERS,
    TF_TYPES,
    Analyzer,
    PlotData,
    TfAnalyzer,
    TfSummary,
)
from bagintel.analysis.series import DEFAULT_MAX_POINTS
from bagintel.core.errors import InvalidInputError
from bagintel.core.logging import get_logger
from bagintel.core.models import DecodeStatus, Issue
from bagintel.inventory.scanner import open_bag
from bagintel.services.rates import to_ns

log = get_logger("analyze")
ProgressFn = Callable[[int, int | None], None]


@dataclass(frozen=True)
class AnalysisReport:
    """Result of ``analyze_bag``. ``plots`` holds bounded arrays and is not serialized."""

    input_path: Path
    display_name: str
    tool_version: str
    generated_at: str
    config: dict
    bag_start_ns: int | None
    messages_scanned: int
    elapsed_s: float
    quality: tuple[TopicQuality, ...]
    sensors: tuple[Any, ...]  # OdometrySummary | ImuSummary | ... (each has .kind, .topic)
    tf: TfSummary | None
    issues: tuple[Issue, ...]
    plots: tuple[PlotData, ...] = field(default=(), metadata={"json": False}, repr=False)

    def sensor(self, topic: str) -> Any | None:
        return next((s for s in self.sensors if s.topic == topic), None)


def analyze_bag(
    path: Path | str,
    *,
    topics: set[str] | None = None,
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    max_plot_points: int = DEFAULT_MAX_POINTS,
    progress: ProgressFn | None = None,
) -> AnalysisReport:
    """Decode every selected message once and summarize quality and sensor content.

    Topics whose type has no specialised analyzer still get decode accounting, frame-ID
    and NaN/inf checks.
    """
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
        selected = [t for t in summary.topics if topics is None or t.name in topics]
        total = sum(t.message_count or 0 for t in selected) if w_start is None and w_end is None \
            else None
        quality = {t.name: QualityAccumulator(t.name, t.message_type) for t in selected}
        analyzers: dict[str, Analyzer] = {}
        for t in selected:
            cls = ANALYZERS.get(t.message_type)
            if cls is not None:
                analyzers[t.name] = cls(t.name, t.message_type, max_points=max_plot_points)
        tf = TfAnalyzer()
        n = 0
        for rec in reader.iter_records(topics=topics, start_ns=w_start, end_ns=w_end):
            d = reader.decode(rec)
            quality[rec.topic].add(rec.log_time_ns, d.decode_status, d.decoded, d.decode_error)
            if d.decode_status is DecodeStatus.DECODED:
                if (a := analyzers.get(rec.topic)) is not None:
                    a.add(rec.log_time_ns, d.decoded)
                elif rec.message_type in TF_TYPES:
                    tf.add(rec.topic, rec.log_time_ns, d.decoded)
            n += 1
            if progress and n % 5000 == 0:
                progress(n, total)
        if progress:
            progress(n, total)

    issues: list[Issue] = list(summary.issues)
    q_out = []
    for name in sorted(quality):
        q, qi = quality[name].finalize()
        q_out.append(q)
        already = {(i.topic, i.code) for i in issues}
        issues.extend(i for i in qi if (i.topic, i.code) not in already)
    sensors, plots = [], []
    for name in sorted(analyzers):
        s, si, p = analyzers[name].finalize()
        sensors.append(s)
        issues.extend(si)
        if p is not None:
            plots.append(p)
    tf_summary, tf_issues = tf.finalize()
    issues.extend(tf_issues)
    elapsed = time.perf_counter() - t0
    log.info("analyze done", extra={"ctx": {"input_path": summary.input_path, "messages": n}})
    return AnalysisReport(
        input_path=summary.input_path,
        display_name=summary.display_name,
        tool_version=__version__,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        config={"topics": sorted(topics) if topics else None,
                "start_s": None if start_s is None else str(start_s),
                "end_s": None if end_s is None else str(end_s),
                "type_profile": summary.type_profile.name,
                "time_basis_for_series": "log_time",
                "max_plot_points": max_plot_points},
        bag_start_ns=start,
        messages_scanned=n,
        elapsed_s=round(elapsed, 3),
        quality=tuple(q_out),
        sensors=tuple(sensors),
        tf=tf_summary,
        issues=tuple(issues),
        plots=tuple(plots),
    )
