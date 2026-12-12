"""Write a ``RatesReport`` to ``rates.json`` and ``rates.csv``."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from bagintel.core.models import to_jsonable
from bagintel.reporting.io import (
    atomic_write_text,
    check_output_dir,
    dumps_json,
    refuse_existing,
)
from bagintel.reporting.json_output import JSON_SCHEMA_VERSION

CSV_FIELDS = [
    "topic", "message_type", "source", "count", "period_count", "median_rate_hz",
    "mean_rate_hz", "average_rate_over_span_hz", "mean_period_ns", "median_period_ns",
    "std_period_ns", "min_period_ns", "max_period_ns", "p95_period_ns", "p99_period_ns",
    "duplicate_count", "backward_count", "largest_backward_ns", "gap_count",
    "gap_threshold_ns", "gap_threshold_basis", "first_ns", "last_ns", "quantile_method",
]


def rates_to_json(report) -> dict:
    """JSON document for a rates report (integers stay integers)."""
    return {"schema_version": JSON_SCHEMA_VERSION, "kind": "rates", **to_jsonable(report)}


def rates_to_csv(report) -> str:
    """One row per topic and timestamp source."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for t in report.topics:
        for stats in (t.log_time, t.header_time):
            if stats is None:
                continue
            row = {k: getattr(stats, k) for k in CSV_FIELDS if hasattr(stats, k)}
            row.update(topic=t.topic, message_type=t.message_type, source=stats.source)
            w.writerow(row)
    return buf.getvalue()


def write_rates(report, out_dir: Path, *, overwrite: bool = False) -> list[Path]:
    """Write ``rates.json`` and ``rates.csv`` into ``out_dir`` (created if needed).

    Raises:
        InvalidInputError: If files exist and ``overwrite`` is false, or the location is unsafe.
    """
    out = check_output_dir(out_dir, report.input_path)
    targets = [out / "rates.json", out / "rates.csv"]
    refuse_existing(targets, overwrite)
    atomic_write_text(targets[0], dumps_json(rates_to_json(report)))
    atomic_write_text(targets[1], rates_to_csv(report))
    return targets
