"""Presentation model shared by the Markdown and HTML reports.

Everything here is plain strings and lists so both renderers show identical content.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bagintel.core.models import Issue, Severity
from bagintel.core.timefmt import human_bytes, human_duration, iso_utc
from bagintel.reporting.text import fmt_float, fmt_ms, sensor_lines, tf_lines

SEVERITY_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}

STANDING_LIMITATIONS = (
    ("Rates, gaps and offsets are computed from recorded timestamps (log time = when the "
    "recorder received the message; header time = as stamped by the publisher). They do "
    "not measure sensor hardware timing."),
    ("Header time is used as recorded; clock jumps or a wrong publisher clock show up as "
    "anomalies, not corrected values."),
    ("Period quantiles are exact up to 2,000,000 periods per series, then come from a "
    "histogram with 1% relative bins."),
    ("Synchronization offsets show how closely stored timestamps align, not how accurately "
    "the sensors were synchronized."),
    ("Sensor checks are plausibility checks on message content (NaN/inf, size fields, "
    "frames, quaternion norms); they cannot detect wrong-but-plausible values."),
    "Odometry displacement is the robot's own estimate in its odom frame, not ground truth.",
)


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    align: list[str] = field(default_factory=list)  # "l" | "r" per column


@dataclass
class Figure:
    path: str  # relative to the report directory
    caption: str


@dataclass
class Block:
    """A titled group of lines, an optional table and figures."""

    anchor: str
    title: str
    lines: list[str] = field(default_factory=list)
    table: Table | None = None
    figures: list[Figure] = field(default_factory=list)


@dataclass
class Section:
    anchor: str
    title: str
    intro: list[str] = field(default_factory=list)
    table: Table | None = None
    blocks: list[Block] = field(default_factory=list)


@dataclass
class ReportView:
    title: str
    subtitle: str
    generated: str
    sections: list[Section]
    issue_counts: dict[str, int]
    issues: list[Issue]


def _anchor(text: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-") or "x"


def merge_issues(*groups: tuple[Issue, ...] | list[Issue]) -> list[Issue]:
    """All issues, duplicates (same severity, code, topic, message) removed, worst first."""
    seen: set[tuple] = set()
    out: list[Issue] = []
    for g in groups:
        for i in g:
            key = (i.severity, i.code, i.topic, i.message)
            if key not in seen:
                seen.add(key)
                out.append(i)
    return sorted(out, key=lambda i: (SEVERITY_ORDER[i.severity], i.topic or "", i.code))


def _hz(stats: Any) -> str:
    return "-" if stats is None or stats.median_rate_hz is None else f"{stats.median_rate_hz:.2f}"


def build_view(rep: Any, plot_files: dict[str, list[str]]) -> ReportView:
    """Turn a ``FullReport`` into sections. ``plot_files``: topic or key -> relative PNGs."""
    s, rates, an, sync = rep.summary, rep.rates, rep.analysis, rep.sync
    issues = merge_issues(an.issues, rates.issues, sync.issues if sync else ())
    counts = {sev.value: sum(1 for i in issues if i.severity is sev) for sev in Severity}
    sections: list[Section] = []

    window = ""
    if rep.config.get("start_s") or rep.config.get("end_s"):
        window = (f"Analysis window: {rep.config.get('start_s') or 'start'} .. "
                  f"{rep.config.get('end_s') or 'end'} s after the bag start (log time).")
    overview = Table(["Property", "Value"], [
        ["Bag", s.display_name], ["Path", str(s.input_path)],
        ["Storage", s.storage_format.value
         + (f", {s.compression_format} {s.compression_mode}" if s.compression_mode else "")],
        ["Metadata version", "n/a" if s.metadata_version is None else str(s.metadata_version)],
        ["ROS distro (bag)", s.ros_distro or "not recorded"],
        ["Type profile", f"{s.type_profile.name} ({s.type_profile.source.replace('_', ' ')})"],
        ["Start (log time)", iso_utc(s.start_time_ns) or "n/a"],
        ["End (log time)", iso_utc(s.end_time_ns) or "n/a"],
        ["Duration", human_duration(s.duration_ns)],
        ["Messages", "n/a" if s.message_count is None else f"{s.message_count:,}"],
        ["Topics", str(len(s.topics))],
        ["Storage files", f"{len(s.files)} ({human_bytes(s.total_size_bytes)})"],
        ["Issues", ", ".join(f"{v} {k}" for k, v in counts.items())],
    ], ["l", "l"])
    sections.append(Section("overview", "Overview", [window] if window else [], overview))

    q = {t.topic: t for t in an.quality}
    r = {t.topic: t for t in rates.topics}
    rows = []
    for t in s.topics:
        qt, rt = q.get(t.name), r.get(t.name)
        decoded = qt.decode_counts.get("decoded", 0) if qt else 0
        frames = ", ".join(f or "''" for f in list(qt.frame_ids)[:2]) if qt and qt.has_header \
            else ("no header" if qt else "-")
        if qt and (len(qt.frame_ids) > 2 or qt.other_frame_id_messages):
            frames += " ..."
        rows.append([t.name, t.message_type,
                     "n/a" if t.message_count is None else f"{t.message_count:,}",
                     t.schema_source.value, _hz(rt.log_time if rt else None),
                     _hz(rt.header_time if rt else None),
                     f"{(qt.messages - decoded) if qt else 0:,}", frames])
    sections.append(Section("topics", "Topics", [
        ("Median rates from log time and header time. 'Not decoded' counts messages that could "
        "not be deserialized in the analysis pass.")],
        Table(["Topic", "Type", "Messages", "Schema", "Log Hz", "Header Hz", "Not decoded",
               "frame_id"], rows, ["l", "l", "r", "l", "r", "r", "r", "l"])))

    rrows = []
    for t in rates.topics:
        for st in (t.log_time, t.header_time):
            if st is None or st.count == 0:
                continue
            rrows.append([t.topic, st.source.replace("_", " "), f"{st.count:,}",
                          fmt_float(st.median_rate_hz), fmt_float(st.mean_rate_hz),
                          fmt_ms(st.median_period_ns), fmt_ms(st.std_period_ns),
                          fmt_ms(st.p95_period_ns), fmt_ms(st.max_period_ns),
                          f"{st.gap_count:,}", f"{st.duplicate_count:,}",
                          f"{st.backward_count:,}"])
    gap_rule = (f"--gap-ms {rep.config['gap_ms']}" if rep.config.get("gap_ms")
                else f"{rep.config.get('gap_factor') or 3} x median period")
    rate_blocks = []
    if "rates" in plot_files:
        rate_blocks.append(Block("rates-plot", "Median rate per topic",
                                 figures=[Figure(p, "Median rate per topic (log scale)")
                                          for p in plot_files["rates"]]))
    sections.append(Section("rates", "Rates and timing", [
        (f"Periods are differences of consecutive timestamps (ms). Gap rule: {gap_rule}. "
        "Duplicates and backward steps are counted separately and excluded from periods.")],
        Table(["Topic", "Source", "Count", "Median Hz", "Mean Hz", "Median ms", "Std ms",
               "P95 ms", "Max ms", "Gaps", "Dup", "Back"], rrows,
              ["l", "l"] + ["r"] * 10), rate_blocks))

    blocks = []
    for sensor in an.sensors:
        figs = [Figure(p, f"{sensor.topic}: {p.rsplit('_', 1)[-1].removesuffix('.png')}")
                for p in plot_files.get(sensor.topic, [])]
        blocks.append(Block(_anchor("sensor-" + sensor.topic), f"{sensor.topic} ({sensor.kind})",
                            sensor_lines(sensor), figures=figs))
    if an.tf:
        blocks.append(Block("tf", "TF", tf_lines(an.tf, max_dynamic=50)))
    nonfinite = [[t.topic, f"{t.nonfinite_messages:,}",
                  ", ".join(f"{k} ({v:,})" for k, v in list(t.nonfinite_values.items())[:4])]
                 for t in an.quality if t.nonfinite_messages]
    if nonfinite:
        blocks.append(Block("nonfinite", "NaN / inf values", table=Table(
            ["Topic", "Messages", "Fields"], nonfinite, ["l", "r", "l"])))
    sections.append(Section("sensors", "Sensor summaries", [
        "Content checks on every decoded message. Units are those of the message definitions."
    ], blocks=blocks))

    if sync:
        c = sync.config
        srows = []
        for p in sync.pairs:
            o = p.offsets
            srows.append([p.target + (" *" if p.mixed_sources else ""),
                          f"{p.reference_source} / {p.target_source}".replace("_time", ""),
                          f"{p.reference_count:,}", f"{p.target_count:,}", f"{p.matched:,}",
                          f"{p.unmatched_reference:,}", f"{p.unmatched_target:,}",
                          fmt_ms(o.abs_median_ns), fmt_ms(o.abs_p95_ns), fmt_ms(o.abs_max_ns),
                          fmt_ms(o.signed_median_ns)])
        figs = [Figure(f, "offset histogram and offset over time")
                for f in plot_files.get("sync", [])]
        sections.append(Section("sync", "Timestamp alignment", [
            (f"Reference {c['reference']}; tolerance ±{c['tolerance_ns'] / 1e6:g} ms; "
            f"algorithm: {c['algorithm']}. Offsets are {c['offset_sign']}."), sync.note]
            + (["* compares header time with log time (--allow-mixed)."]
               if any(p.mixed_sources for p in sync.pairs) else []),
            Table(["Target", "Sources", "Ref n", "Tgt n", "Matched", "Unm. ref", "Unm. tgt",
                   "|off| med ms", "|off| p95 ms", "|off| max ms", "Signed med ms"], srows,
                  ["l", "l"] + ["r"] * 9), [Block("sync-plots", "Plots", figures=figs)]
            if figs else []))

    sections.append(Section("issues", "Issues", [
        "Observations with evidence; one anomaly does not mean the data is corrupt."]))

    lim = list(STANDING_LIMITATIONS)
    undecodable = [t.name for t in s.topics if t.schema_source.value in ("missing", "schemaless")]
    if undecodable:
        lim.insert(0, f"No message definition for {', '.join(undecodable)}: these topics are "
                      "counted but not decoded. Supply definitions with --msg-defs.")
    if s.user_definition_types:
        lim.insert(0, "User-supplied definitions were used for: "
                   + ", ".join(s.user_definition_types))
    sections.append(Section("limitations", "Limitations and method", lim))
    sections.append(Section("provenance", "Provenance", [], Table(["Item", "Value"], [
        ["Tool", f"bagintel {rep.tool_version}"], ["Generated", rep.generated_at],
        ["Analysis time", f"{rep.elapsed_s:.2f} s"],
        ["Storage files", "; ".join(f"{f.path.name} ({human_bytes(f.size_bytes)})"
                                    for f in s.files)],
        ["Options", ", ".join(f"{k}={v}" for k, v in rep.config.items() if v is not None)
         or "defaults"],
    ], ["l", "l"])))
    return ReportView(title=f"Bag report: {s.display_name}",
                      subtitle=f"{s.storage_format.value} bag, {human_duration(s.duration_ns)}, "
                               f"{len(s.topics)} topics",
                      generated=f"Generated {rep.generated_at} by bagintel {rep.tool_version}",
                      sections=sections, issue_counts=counts, issues=issues)
