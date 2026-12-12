"""HTML snippets for the GUI's text panels (pure functions, no Qt)."""

from __future__ import annotations

from html import escape
from typing import Any

from bagintel.core.models import BagSummary, Issue
from bagintel.core.timefmt import human_bytes, human_duration, iso_utc
from bagintel.reporting.text import fmt_float, fmt_ms, sensor_lines, tf_lines

CSS = """<style>
body { font-family: sans-serif; font-size: 10pt; }
h2 { font-size: 13pt; margin: 4px 0 6px 0; }
h3 { font-size: 11pt; margin: 12px 0 4px 0; }
table { border-collapse: collapse; }
td, th { padding: 2px 10px 2px 0; text-align: left; vertical-align: top; }
th { color: #5d6872; font-weight: normal; }
td.r, th.r { text-align: right; }
.muted { color: #5d6872; }
.error { color: #b3261e; } .warning { color: #a15c00; } .info { color: #1f6fb2; }
pre { font-family: monospace; font-size: 9pt; margin: 0; }
</style>"""


def _kv(rows: list[tuple[str, str]]) -> str:
    return "<table>" + "".join(f"<tr><th>{escape(k)}</th><td>{escape(v)}</td></tr>"
                               for k, v in rows) + "</table>"


def issues_html(issues: list[Issue]) -> str:
    if not issues:
        return "<p class='muted'>No issues.</p>"
    return "".join(
        f"<p><span class='{i.severity.value}'><b>{i.severity.value}</b></span> "
        f"<code>{escape(i.code)}</code>: {escape(i.message)}</p>" for i in issues)


def summary_html(s: BagSummary, issue_counts: dict[str, int]) -> str:
    profile = f"{s.type_profile.name} ({s.type_profile.source.replace('_', ' ')})"
    schemas: dict[str, int] = {}
    for t in s.topics:
        schemas[t.schema_source.value] = schemas.get(t.schema_source.value, 0) + 1
    rows = [
        ("Path", str(s.input_path)),
        ("Storage", s.storage_format.value
         + (f", {s.compression_format} {s.compression_mode}" if s.compression_mode else "")),
        ("Metadata version", "n/a" if s.metadata_version is None else str(s.metadata_version)),
        ("ROS distro (bag)", s.ros_distro or "not recorded"),
        ("Type profile", profile),
        ("Start (log time)", iso_utc(s.start_time_ns) or "n/a"),
        ("End (log time)", iso_utc(s.end_time_ns) or "n/a"),
        ("Duration", human_duration(s.duration_ns)),
        ("Messages", "n/a" if s.message_count is None else f"{s.message_count:,}"),
        ("Topics", str(len(s.topics))),
        ("Storage files", f"{len(s.files)} ({human_bytes(s.total_size_bytes)})"),
        ("Schemas", ", ".join(f"{k} {v}" for k, v in sorted(schemas.items()))),
        ("Issues", ", ".join(f"{v} {k}" for k, v in issue_counts.items()) or "none"),
    ]
    if s.user_definition_types:
        rows.append(("User definitions", ", ".join(s.user_definition_types)))
    return f"{CSS}<h2>{escape(s.display_name)}</h2>{_kv(rows)}"


def _rates_table(r: Any) -> str:
    head = ("Source", "Count", "Median Hz", "Mean Hz", "Median ms", "Std ms", "P95 ms",
            "Max ms", "Gaps", "Dup", "Back")
    rows = []
    for st in (r.log_time, r.header_time):
        if st is None or st.count == 0:
            continue
        cells = (st.source.replace("_", " "), f"{st.count:,}", fmt_float(st.median_rate_hz),
                 fmt_float(st.mean_rate_hz), fmt_ms(st.median_period_ns),
                 fmt_ms(st.std_period_ns), fmt_ms(st.p95_period_ns), fmt_ms(st.max_period_ns),
                 f"{st.gap_count:,}", f"{st.duplicate_count:,}", f"{st.backward_count:,}")
        rows.append("<tr>" + "".join(
            f"<td class='{'r' if k else ''}'>{escape(c)}</td>" for k, c in enumerate(cells))
            + "</tr>")
    if not rows:
        return "<p class='muted'>No timestamps.</p>"
    hdr = "".join(f"<th class='{'r' if k else ''}'>{h}</th>" for k, h in enumerate(head))
    gaps = []
    for st in (r.log_time, r.header_time):
        if st and st.largest_gaps:
            g = st.largest_gaps[0]
            gaps.append(f"largest {st.source.replace('_', ' ')} gap: "
                        f"{g.duration_ns / 1e6:.1f} ms at {iso_utc(g.start_ns)}")
    extra = "".join(f"<p class='muted'>{escape(x)}</p>" for x in gaps)
    return f"<table><tr>{hdr}</tr>{''.join(rows)}</table>{extra}"


def topic_html(summary: BagSummary, topic: str, rates: Any, analysis: Any,
               issues: list[Issue]) -> str:
    """Everything known about one topic."""
    t = summary.topic(topic)
    if t is None:
        return ""
    rows = [("Type", t.message_type),
            ("Messages", "n/a" if t.message_count is None else f"{t.message_count:,}"),
            ("Schema", t.schema_source.value + (f" ({t.definition_format})"
                                                 if t.definition_format else "")),
            ("Serialization", t.serialization_format or "n/a")]
    if t.type_hash:
        rows.append(("Type hash", t.type_hash))
    if t.decode_check is not None:
        dc = t.decode_check
        rows.append(("Decode check", dc.status.value + (f": {dc.error}" if dc.error else "")))
    if t.offered_qos_profiles:
        rows.append(("QoS", "; ".join(t.offered_qos_profiles)))
    if t.connection_count > 1:
        rows.append(("Connections", str(t.connection_count)))
    parts = [CSS, f"<h2>{escape(topic)}</h2>", _kv(rows)]

    r = next((x for x in rates.topics if x.topic == topic), None) if rates else None
    parts.append("<h3>Timing</h3>")
    if r is None:
        parts.append("<p class='muted'>Not computed yet (Rates).</p>")
    else:
        parts.append(_rates_table(r))
        hs = {k: v for k, v in r.header_status_counts.items() if k != "ok" and v}
        if hs:
            parts.append(f"<p class='warning'>Header: "
                         f"{escape(', '.join(f'{k} {v:,}' for k, v in hs.items()))}</p>")

    parts.append("<h3>Content</h3>")
    if analysis is None:
        parts.append("<p class='muted'>Not analysed yet (Analyze).</p>")
    else:
        q = next((x for x in analysis.quality if x.topic == topic), None)
        if q is not None:
            frames = ", ".join(f"{f or chr(39) * 2} ({n:,})" for f, n in q.frame_ids.items())
            qrows = [("Decoded", ", ".join(f"{k} {v:,}" for k, v in q.decode_counts.items())),
                     ("frame_id", frames if q.has_header else "no header")]
            if q.nonfinite_messages:
                qrows.append(("NaN/inf", ", ".join(f"{k} ({v:,})"
                                                    for k, v in q.nonfinite_values.items())))
            if q.first_decode_error:
                qrows.append(("First decode error", q.first_decode_error))
            parts.append(_kv(qrows))
        sensor = next((x for x in analysis.sensors if x.topic == topic), None)
        lines = sensor_lines(sensor) if sensor is not None else []
        if analysis.tf is not None and topic in analysis.tf.topics:
            lines += tf_lines(analysis.tf, max_dynamic=30)
        if lines:
            parts.append("<pre>" + escape("\n".join(lines)) + "</pre>")

    parts.append("<h3>Issues</h3>")
    parts.append(issues_html([i for i in issues if i.topic == topic]))
    return "".join(parts)
