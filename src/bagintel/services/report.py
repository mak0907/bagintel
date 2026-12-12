"""``report`` service: inspect + rates + analyze (+ optional sync) for one bag."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bagintel import __version__
from bagintel.core.models import BagSummary
from bagintel.inventory.scanner import inspect_bag
from bagintel.services.analyze import AnalysisReport, analyze_bag
from bagintel.services.rates import RatesReport, analyze_rates
from bagintel.services.sync import SyncReport, analyze_sync

StageFn = Callable[[str], None]
ProgressFn = Callable[[int, int | None], None]


@dataclass(frozen=True)
class FullReport:
    """Everything one ``bagintel report`` run computed (each part is also usable alone)."""

    tool_version: str
    generated_at: str
    elapsed_s: float
    config: dict
    summary: BagSummary
    rates: RatesReport
    analysis: AnalysisReport
    sync: SyncReport | None


def build_report(
    path: Path | str,
    *,
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    gap_ms: str | float | None = None,
    gap_factor: float | None = 3.0,
    sync_reference: str | None = None,
    sync_topics: list[str] | None = None,
    sync_source: str = "header",
    sync_tolerance_ms: str | float = "20",
    sync_allow_mixed: bool = False,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    stage: StageFn | None = None,
    progress: ProgressFn | None = None,
) -> FullReport:
    """Run all analyses (three or four streaming passes over the bag).

    Raises:
        InvalidInputError / BagReadError: As the individual services.
    """
    t0 = time.perf_counter()
    common = {"ros_profile": ros_profile, "msg_defs": msg_defs}

    def say(s: str) -> None:
        if stage:
            stage(s)

    say("inspect")
    summary = inspect_bag(path, **common)
    say("rates")
    rates = analyze_rates(path, gap_ms=gap_ms, gap_factor=gap_factor, start_s=start_s,
                          end_s=end_s, progress=progress, **common)
    say("analyze")
    analysis = analyze_bag(path, start_s=start_s, end_s=end_s, progress=progress, **common)
    sync = None
    if sync_reference:
        say("sync")
        sync = analyze_sync(path, reference=sync_reference, targets=sync_topics or [],
                            timestamp_source=sync_source, tolerance_ms=sync_tolerance_ms,
                            allow_mixed=sync_allow_mixed, start_s=start_s, end_s=end_s,
                            progress=progress, **common)
    return FullReport(
        tool_version=__version__,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        elapsed_s=round(time.perf_counter() - t0, 3),
        config={"start_s": None if start_s is None else str(start_s),
                "end_s": None if end_s is None else str(end_s),
                "gap_ms": None if gap_ms is None else str(gap_ms), "gap_factor": gap_factor,
                "sync_reference": sync_reference, "sync_topics": sync_topics,
                "ros_profile": ros_profile, "msg_defs": None if msg_defs is None
                else str(msg_defs)},
        summary=summary, rates=rates, analysis=analysis, sync=sync)
