"""Terminal rendering of models with rich. Presentation only: no bag access here."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from bagintel.core.models import BagSummary, Issue, SchemaSource, Severity
from bagintel.core.timefmt import human_bytes, human_duration, iso_utc
from bagintel.reporting.text import fmt_float as _f
from bagintel.reporting.text import fmt_ms as _ms
from bagintel.reporting.text import sensor_lines

_SEV_STYLE = {Severity.INFO: "cyan", Severity.WARNING: "yellow", Severity.ERROR: "red bold"}
_SCHEMA_STYLE = {
    SchemaSource.EMBEDDED: "green",
    SchemaSource.USER: "green",
    SchemaSource.PROFILE: "blue",
    SchemaSource.MISSING: "red",
    SchemaSource.SCHEMALESS: "red",
}


def _fmt_count(n: int | None) -> str:
    return "n/a" if n is None else f"{n:,}"


def render_summary(console: Console, s: BagSummary) -> None:
    """Compact bag overview plus issues."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold")
    grid.add_column()
    profile = f"{s.type_profile.name} ({s.type_profile.source.replace('_', ' ')})"
    rows = [
        ("Bag", s.display_name),
        ("Path", str(s.input_path)),
        ("Input", s.input_kind.value.replace("_", " ")),
        ("Storage", s.storage_format.value
         + (f", {s.compression_format} {s.compression_mode}" if s.compression_mode else "")),
        ("Metadata version", "n/a" if s.metadata_version is None else str(s.metadata_version)),
        ("ROS distro (bag)", s.ros_distro or "not recorded"),
        ("Type profile", profile),
        ("Start (log time)", iso_utc(s.start_time_ns) or "n/a"),
        ("End (log time)", iso_utc(s.end_time_ns) or "n/a"),
        ("Duration", human_duration(s.duration_ns)),
        ("Messages", _fmt_count(s.message_count)),
        ("Topics", str(len(s.topics))),
        ("Storage files", f"{len(s.files)} ({human_bytes(s.total_size_bytes)})"),
    ]
    if s.user_definition_types:
        rows.append(("User definitions", ", ".join(s.user_definition_types)))
    for k, v in rows:
        grid.add_row(k, v)
    console.print(grid)
    schema_counts: dict[str, int] = {}
    for t in s.topics:
        schema_counts[t.schema_source.value] = schema_counts.get(t.schema_source.value, 0) + 1
    console.print("Schemas: " + ", ".join(f"{k}={v}" for k, v in sorted(schema_counts.items())))
    render_issues(console, s.issues)


def render_issues(console: Console, issues: tuple[Issue, ...]) -> None:
    """Print issues, most severe first."""
    if not issues:
        console.print("[green]No issues found.[/green]")
        return
    order = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    console.print(f"\n[bold]Issues ({len(issues)})[/bold]")
    for i in sorted(issues, key=lambda x: (order[x.severity], x.topic or "", x.code)):
        where = f" {i.topic}" if i.topic else ""
        style = _SEV_STYLE[i.severity]
        console.print(f"[{style}]{i.severity.value:<7}[/{style}] {i.code}{where}: {i.message}",
                      highlight=False)


def render_topics(console: Console, s: BagSummary, *, show_qos: bool = False) -> None:
    """Topic inventory table."""
    table = Table(title=f"{s.display_name}: {len(s.topics)} topics", title_justify="left")
    table.add_column("Topic", no_wrap=True)
    table.add_column("Type", no_wrap=True)
    table.add_column("Count", justify="right")
    table.add_column("Avg rate*", justify="right")
    table.add_column("Schema")
    has_check = any(t.decode_check for t in s.topics)
    if has_check:
        table.add_column("Decode")
    if show_qos:
        table.add_column("QoS", overflow="fold")
    dur_s = s.duration_ns / 1e9 if s.duration_ns else None
    for t in s.topics:
        rate = (f"{t.message_count / dur_s:.2f} Hz"
                if dur_s and t.message_count else "-")
        style = _SCHEMA_STYLE[t.schema_source]
        schema = f"[{style}]{t.schema_source.value}[/{style}]"
        row = [t.name, t.message_type, _fmt_count(t.message_count), rate, schema]
        if has_check:
            c = t.decode_check
            row.append("-" if c is None else
                       "[green]ok[/green]" if c.status.value == "decoded"
                       else f"[red]{c.status.value}[/red]")
        if show_qos:
            row.append("; ".join(sorted(set(t.offered_qos_profiles))) or "-")
        table.add_row(*row)
    console.print(table)
    console.print("* count / bag duration: an average over the whole bag, "
                  "not the publication rate (see `bagintel rates`).",
                  style="dim", highlight=False)


def render_rates(console: Console, report) -> None:
    """Two tables (log time, header time) plus issues."""
    from bagintel.core.timefmt import human_duration

    window = ""
    if report.window_start_ns is not None or report.window_end_ns is not None:
        window = f", window {report.config['start_s'] or 'start'}..{report.config['end_s'] or 'end'} s"
    console.print(f"[bold]{report.display_name}[/bold]: {report.messages_scanned:,} messages "
                  f"scanned in {report.elapsed_s:.2f}s{window}", highlight=False)
    for source, title in (("log_time", "Log time: when the recorder stored each message"),
                          ("header_time", "Header time: header.stamp, in log-time order")):
        rows = [(t, getattr(t, source)) for t in report.topics if getattr(t, source)]
        if not rows:
            continue
        table = Table(title=title, title_justify="left")
        table.add_column("Topic", no_wrap=True)
        table.add_column("Count", justify="right")
        table.add_column("Median Hz", justify="right")
        table.add_column("Mean Hz", justify="right")
        table.add_column("p50 ms", justify="right")
        table.add_column("p95 ms", justify="right")
        table.add_column("Max ms", justify="right")
        table.add_column("Std ms", justify="right")
        table.add_column("Dup", justify="right")
        table.add_column("Back", justify="right")
        table.add_column("Gaps", justify="right")
        for t, s in rows:
            def warn(n: int, style: str = "yellow") -> str:
                return f"[{style}]{n}[/{style}]" if n else "0"
            table.add_row(t.topic, f"{s.count:,}", _f(s.median_rate_hz), _f(s.mean_rate_hz),
                          _ms(s.median_period_ns), _ms(s.p95_period_ns), _ms(s.max_period_ns),
                          _ms(s.std_period_ns), warn(s.duplicate_count, "cyan"),
                          warn(s.backward_count), warn(s.gap_count))
        console.print(table)
    no_header = [t.topic for t in report.topics
                 if t.header_status_counts.get("no_header") == t.message_count and t.message_count]
    if no_header and report.config["header_time"]:
        console.print(f"No std_msgs/Header (log time only): {', '.join(no_header)}",
                      style="dim", highlight=False)
    basis = ("absolute " + f"{report.config['gap_threshold_ms']:g} ms"
             if report.config["gap_threshold_ms"] is not None
             else f"{report.config['gap_factor']:g} x each series' median period")
    console.print(f"Gaps: periods above {basis}. Dup/Back: zero/negative steps between "
                  "consecutive messages, excluded from period statistics. "
                  f"Bag span: {human_duration(_span(report))}.", style="dim", highlight=False)
    render_issues(console, report.issues)


def _span(report) -> int | None:
    spans = [t.log_time.span_ns for t in report.topics if t.log_time and t.log_time.span_ns]
    return max(spans) if spans else None


def render_analysis(console: Console, r) -> None:
    """Decode/quality table, one block per sensor summary, TF overview, issues."""
    console.print(f"[bold]{r.display_name}[/bold]: {r.messages_scanned:,} messages decoded in "
                  f"{r.elapsed_s:.2f}s", highlight=False)
    q = Table(title="Data quality", title_justify="left")
    for col, just in (("Topic", "left"), ("Msgs", "right"), ("Decoded", "right"),
                      ("Not decoded", "right"), ("frame_id", "left"), ("Empty frame", "right"),
                      ("NaN/inf msgs", "right")):
        q.add_column(col, justify=just, no_wrap=col == "Topic")
    for t in r.quality:
        ok = t.decode_counts.get("decoded", 0)
        bad = t.messages - ok
        frames = ", ".join(f or "''" for f in list(t.frame_ids)[:2])
        if len(t.frame_ids) > 2 or t.other_frame_id_messages:
            frames += " ..."
        q.add_row(t.topic, f"{t.messages:,}", f"{ok:,}",
                  f"[red]{bad:,}[/red]" if bad else "0",
                  frames if t.has_header else "[dim]no header[/dim]",
                  f"[yellow]{t.empty_frame_id_messages:,}[/yellow]"
                  if t.empty_frame_id_messages else "0",
                  f"[red]{t.nonfinite_messages:,}[/red]" if t.nonfinite_messages else "0")
    console.print(q)

    for s in r.sensors:
        console.print(f"\n[bold]{s.topic}[/bold] [dim]({s.kind})[/dim]", highlight=False)
        lines = sensor_lines(s)
        for line in lines:
            console.print(f"  {line}", highlight=False, markup=False)

    if r.tf:
        tf = r.tf
        console.print(f"\n[bold]TF[/bold] [dim]({', '.join(tf.topics)})[/dim]: "
                      f"{tf.transforms:,} transforms, {len(tf.edges)} parent->child pairs, "
                      f"{len(tf.frames)} frames, root(s): {', '.join(tf.roots) or 'none'}",
                      highlight=False)
        dynamic = [e for e in tf.edges if not e.static]
        n_static = len(tf.edges) - len(dynamic)
        console.print(f"  {n_static} static pair(s); dynamic pairs (header-stamp median rate):",
                      style="dim", highlight=False)
        for e in sorted(dynamic, key=lambda e: (e.parent, e.child))[:12]:
            rate = "n/a" if e.median_rate_hz is None else f"{e.median_rate_hz:.2f} Hz"
            console.print(f"  {e.parent} -> {e.child}: {rate} ({', '.join(e.topics)})",
                          highlight=False, markup=False)
        if len(dynamic) > 12:
            console.print(f"  ... {len(dynamic) - 12} more dynamic pairs", style="dim")
    render_issues(console, r.issues)


def render_sync(console: Console, r) -> None:
    """Source table, pair table, note and issues."""
    c = r.config
    console.print(f"[bold]{r.display_name}[/bold]: reference [bold]{c['reference']}[/bold], "
                  f"tolerance ±{c['tolerance_ns'] / 1e6:g} ms, "
                  f"{'one-to-one' if c['one_to_one'] else 'nearest'} matching, "
                  f"{r.messages_scanned:,} messages in {r.elapsed_s:.2f}s", highlight=False)
    src = Table(title="Timestamp source per topic", title_justify="left")
    for col in ("Topic", "Source", "Messages", "Used", "Excluded"):
        src.add_column(col, justify="left" if col in ("Topic", "Source") else "right",
                       no_wrap=col == "Topic")
    for s in r.sources:
        label = s.source.replace("_", " ")
        if s.fallback:
            label = f"[yellow]{label} (fallback)[/yellow]"
        src.add_row(s.topic, label, f"{s.messages:,}", f"{s.used_stamps:,}",
                    f"{sum(s.excluded_stamps.values()):,}")
    console.print(src)
    t = Table(title="Offsets: target - reference, matched pairs (ms)", title_justify="left")
    for col in ("Target", "Ref n", "Tgt n", "Matched", "Unm. ref", "Unm. tgt", "Reused",
                "|off| med", "|off| p95", "|off| max", "Signed mean", "Signed med"):
        t.add_column(col, justify="left" if col == "Target" else "right", no_wrap=col == "Target")
    for p in r.pairs:
        o = p.offsets
        mark = " [yellow]*[/yellow]" if p.mixed_sources else ""
        t.add_row(p.target + mark, f"{p.reference_count:,}", f"{p.target_count:,}",
                  f"{p.matched:,}", f"{p.unmatched_reference:,}", f"{p.unmatched_target:,}",
                  f"{p.reused_targets:,}", _ms(o.abs_median_ns), _ms(o.abs_p95_ns),
                  _ms(o.abs_max_ns), _ms(o.signed_mean_ns), _ms(o.signed_median_ns))
    console.print(t)
    if any(p.mixed_sources for p in r.pairs):
        console.print("* compares header time with log time (--allow-mixed)", style="yellow")
    console.print(f"Algorithm: {c['algorithm']}. {r.note}", style="dim", highlight=False)
    render_issues(console, r.issues)
