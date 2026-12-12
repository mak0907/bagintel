"""``bagintel`` command-line interface.

Exit codes:
    0  success (warnings may have been reported)
    1  unexpected internal error
    2  command-line usage error
    3  invalid input (missing path, unsupported format, bad option or definitions)
    4  the bag was recognised but could not be read
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.text import Text

from bagintel import __version__
from bagintel.core.errors import BagIntelError, InvalidInputError
from bagintel.core.logging import configure_logging, get_logger
from bagintel.core.models import BagSummary, to_jsonable
from bagintel.core.optional import require
from bagintel.core.timefmt import iso_utc

app = typer.Typer(
    name="bagintel",
    help="Inspect and analyze ROS 2 bags (SQLite .db3 and MCAP) without a ROS installation.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
log = get_logger("cli")
out = Console()
err = Console(stderr=True)

JSON_SCHEMA_VERSION = 1

BagPath = Annotated[Path, typer.Argument(
    help="Bag directory (with metadata.yaml), .mcap file or rosbag2 .db3 file.",
    show_default=False)]
ProfileOpt = Annotated[str | None, typer.Option(
    "--ros-profile", help="Built-in type store for bags without embedded definitions, e.g. "
    "foxy, humble, jazzy. Default: the bag's recorded distro, else jazzy. See "
    "`bagintel profiles`.", show_default=False)]
MsgDefsOpt = Annotated[Path | None, typer.Option(
    "--msg-defs", help="Folder with custom definitions laid out as "
    "<package>/msg/<Type>.msg (or .idl).", show_default=False)]
JsonOpt = Annotated[bool, typer.Option("--json", help="Print machine-readable JSON to stdout.")]
CheckOpt = Annotated[bool, typer.Option(
    "--check-decode", help="Also decode the first message of every topic to prove the "
    "definitions work (reads until each topic has been seen).")]


class SortKey(StrEnum):
    name = "name"
    count = "count"
    type = "type"


def _run(command: str, fn: Callable[[], Any]) -> Any:
    """Run ``fn``, mapping application errors to messages and exit codes."""
    try:
        return fn()
    except BagIntelError as exc:
        log.info("command failed", extra={"ctx": {"command": command, "error": exc.message}})
        err.print(Text.assemble(("error: ", "red bold"), exc.message), highlight=False)
        if exc.hint:
            err.print(Text.assemble(("hint: ", "yellow"), exc.hint), highlight=False)
        raise typer.Exit(exc.exit_code) from None
    except KeyboardInterrupt:
        err.print("interrupted")
        raise typer.Exit(130) from None
    except Exception as exc:
        log.exception("internal error", extra={"ctx": {"command": command}})
        err.print(Text.assemble(("internal error: ", "red bold"),
                                f"{type(exc).__name__}: {exc}"), highlight=False)
        err.print("Please report this with the command you ran (--log-level debug helps).")
        raise typer.Exit(1) from None


def _summary_json(s: BagSummary) -> dict[str, Any]:
    data = to_jsonable(s)
    data["start_time_iso"] = iso_utc(s.start_time_ns)
    data["end_time_iso"] = iso_utc(s.end_time_ns)
    data["total_size_bytes"] = s.total_size_bytes
    data["time_basis"] = "log_time"
    return {"schema_version": JSON_SCHEMA_VERSION, "tool_version": __version__, "bag": data}


def _print_json(data: Any) -> None:
    sys.stdout.write(json.dumps(data, indent=2) + "\n")


def _inspect(path: Path, ros_profile: str | None, msg_defs: Path | None,
             check_decode: bool) -> BagSummary:
    from bagintel.inventory.scanner import inspect_bag

    return inspect_bag(path, ros_profile=ros_profile, msg_defs=msg_defs,
                       check_decode=check_decode)


def _show_version(value: bool) -> None:
    if value:
        out.print(f"bagintel {__version__}")
        raise typer.Exit(0)


@app.callback()
def _root(
    log_level: Annotated[str, typer.Option(
        "--log-level", help="Structured (JSON) log level on stderr: debug, info, warning, error.",
    )] = "warning",
    version: Annotated[bool, typer.Option(
        "--version", help="Show version and exit.", callback=_show_version, is_eager=True,
    )] = False,
) -> None:
    if log_level.lower() not in ("debug", "info", "warning", "error"):
        raise typer.BadParameter("must be debug, info, warning or error", param_hint="--log-level")
    configure_logging(log_level)


@app.command()
def inspect(
    path: BagPath,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    check_decode: CheckOpt = False,
    as_json: JsonOpt = False,
) -> None:
    """Validate a bag and show a compact summary with any issues."""
    s = _run("inspect", lambda: _inspect(path, ros_profile, msg_defs, check_decode))
    if as_json:
        _print_json(_summary_json(s))
        return
    from bagintel.cli.render import render_summary

    render_summary(out, s)


@app.command()
def topics(
    path: BagPath,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    check_decode: CheckOpt = False,
    sort: Annotated[SortKey, typer.Option(help="Sort order.")] = SortKey.name,
    qos: Annotated[bool, typer.Option("--qos", help="Show offered QoS profiles.")] = False,
    as_json: JsonOpt = False,
) -> None:
    """List topics with type, count, schema status and (optionally) a decode check."""
    s = _run("topics", lambda: _inspect(path, ros_profile, msg_defs, check_decode))
    key = {
        SortKey.name: lambda t: t.name,
        SortKey.count: lambda t: -(t.message_count or 0),
        SortKey.type: lambda t: (t.message_type, t.name),
    }[sort]
    s = dataclasses.replace(s, topics=tuple(sorted(s.topics, key=key)))
    if as_json:
        _print_json({"schema_version": JSON_SCHEMA_VERSION, "tool_version": __version__,
                     "bag": str(s.input_path), "topics": to_jsonable(s.topics),
                     "issues": to_jsonable(s.issues)})
        return
    from bagintel.cli.render import render_issues, render_topics

    render_topics(out, s, show_qos=qos)
    if s.issues:
        render_issues(out, s.issues)


class TimeSource(StrEnum):
    both = "both"
    log = "log"
    header = "header"


@app.command()
def rates(
    path: BagPath,
    topics: Annotated[str | None, typer.Option(
        "--topics", help="Comma-separated topics to analyze (default: all).",
        show_default=False)] = None,
    timestamp_source: Annotated[TimeSource, typer.Option(
        "--timestamp-source", help="log = recorder time, header = header.stamp, both = "
        "each analyzed separately.")] = TimeSource.both,
    gap_ms: Annotated[str | None, typer.Option(
        "--gap-ms", help="Absolute gap threshold in ms (overrides --gap-factor).",
        show_default=False)] = None,
    gap_factor: Annotated[float, typer.Option(
        "--gap-factor", help="Gap threshold as a multiple of each series' median period.",
    )] = 3.0,
    start: Annotated[str | None, typer.Option(
        "--start", help="Window start, seconds after the bag start (log time).",
        show_default=False)] = None,
    end: Annotated[str | None, typer.Option(
        "--end", help="Window end (exclusive), seconds after the bag start (log time).",
        show_default=False)] = None,
    out_dir: Annotated[Path | None, typer.Option(
        "--out", help="Directory for rates.json and rates.csv.", show_default=False)] = None,
    overwrite: Annotated[bool, typer.Option(
        "--overwrite", help="Replace existing output files.")] = False,
    progress: Annotated[bool, typer.Option(
        "--progress/--no-progress", help="Progress bar on stderr (only on a terminal).",
    )] = True,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Message rates and timestamp quality per topic, for log time and header time."""
    from bagintel.services.rates import analyze_rates

    topic_set = {t.strip() for t in topics.split(",") if t.strip()} if topics else None

    def work():
        return _with_progress(_rates, progress and not as_json)

    def _rates(tick):
        report = analyze_rates(
            path, topics=topic_set,
            log_time=timestamp_source is not TimeSource.header,
            header_time=timestamp_source is not TimeSource.log,
            gap_ms=gap_ms, gap_factor=gap_factor, start_s=start, end_s=end,
            ros_profile=ros_profile, msg_defs=msg_defs, progress=tick)
        written = []
        if out_dir is not None:
            from bagintel.reporting.rates_output import write_rates

            written = write_rates(report, out_dir, overwrite=overwrite)
        return report, written

    report, written = _run("rates", work)
    if as_json:
        from bagintel.reporting.rates_output import rates_to_json

        _print_json(rates_to_json(report))
    else:
        from bagintel.cli.render import render_rates

        render_rates(out, report)
    for p in written:
        err.print(f"wrote {p}", highlight=False)


@app.command()
def analyze(
    path: BagPath,
    topics: Annotated[str | None, typer.Option(
        "--topics", help="Comma-separated topics to analyze (default: all).",
        show_default=False)] = None,
    start: Annotated[str | None, typer.Option(
        "--start", help="Window start, seconds after the bag start (log time).",
        show_default=False)] = None,
    end: Annotated[str | None, typer.Option(
        "--end", help="Window end (exclusive), seconds after the bag start (log time).",
        show_default=False)] = None,
    out_dir: Annotated[Path | None, typer.Option(
        "--out", help="Directory for analysis.json and plots/*.png.", show_default=False)] = None,
    plots: Annotated[bool, typer.Option(
        "--plots/--no-plots", help="With --out, also render PNG plots (needs matplotlib).",
    )] = True,
    overwrite: Annotated[bool, typer.Option(
        "--overwrite", help="Replace existing output files.")] = False,
    progress: Annotated[bool, typer.Option(
        "--progress/--no-progress", help="Progress bar on stderr (only on a terminal).",
    )] = True,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Decode every message: data quality plus Odometry/IMU/LaserScan/JointState/TF summaries."""
    from bagintel.services.analyze import analyze_bag

    topic_set = {t.strip() for t in topics.split(",") if t.strip()} if topics else None

    def work():
        if out_dir is not None and plots:
            require("matplotlib", "Plotting", "pass --no-plots")

        def run(tick):
            report = analyze_bag(path, topics=topic_set, start_s=start, end_s=end,
                                 ros_profile=ros_profile, msg_defs=msg_defs, progress=tick)
            written = []
            if out_dir is not None:
                from bagintel.reporting.analysis_output import write_analysis

                written = write_analysis(report, out_dir, overwrite=overwrite, plots=plots)
            return report, written

        return _with_progress(run, progress and not as_json)

    report, written = _run("analyze", work)
    if as_json:
        from bagintel.reporting.analysis_output import analysis_to_json

        sys.stdout.write(json.dumps(analysis_to_json(report), indent=2, allow_nan=False) + "\n")
    else:
        from bagintel.cli.render import render_analysis

        render_analysis(out, report)
    for p in written:
        err.print(f"wrote {p}", highlight=False)


def _with_progress(run: Callable[[Any], Any], enabled: bool) -> Any:
    """Call ``run(tick)`` with a rich progress callback when stderr is a terminal."""
    if not (enabled and err.is_terminal):
        return run(None)
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, TimeElapsedColumn

    with Progress("[progress.description]{task.description}", BarColumn(),
                  MofNCompleteColumn(), TimeElapsedColumn(), console=err,
                  transient=True) as bar:
        task = bar.add_task("scanning", total=None)
        return run(lambda done, total: bar.update(task, completed=done, total=total))


class SyncSource(StrEnum):
    header = "header"
    log = "log"
    auto = "auto"


@app.command()
def report(
    path: BagPath,
    out_dir: Annotated[Path, typer.Option(
        "--out", help="Report directory (report.html/.md/.json and plots/).",
        show_default=False)],
    formats: Annotated[str, typer.Option(
        "--format", help="Comma-separated: html, markdown (md), json, or all.")] = "all",
    sync_reference: Annotated[str | None, typer.Option(
        "--sync-reference", help="Also run sync with this reference topic.",
        show_default=False)] = None,
    sync_topics: Annotated[str | None, typer.Option(
        "--sync-topics", help="Comma-separated sync targets (with --sync-reference).",
        show_default=False)] = None,
    sync_source: Annotated[SyncSource, typer.Option(
        "--sync-timestamp-source", help="Timestamp source for sync (see 'bagintel sync').",
    )] = SyncSource.header,
    sync_tolerance_ms: Annotated[str, typer.Option(
        "--sync-tolerance-ms", help="Sync match tolerance in ms.")] = "20",
    allow_mixed: Annotated[bool, typer.Option(
        "--allow-mixed", help="Sync: allow header time vs log time (labelled).")] = False,
    gap_ms: Annotated[str | None, typer.Option(
        "--gap-ms", help="Absolute gap threshold in ms (default: 3 x median period).",
        show_default=False)] = None,
    start: Annotated[str | None, typer.Option(
        "--start", help="Window start, seconds after the bag start (log time).",
        show_default=False)] = None,
    end: Annotated[str | None, typer.Option(
        "--end", help="Window end (exclusive), seconds after the bag start (log time).",
        show_default=False)] = None,
    plots: Annotated[bool, typer.Option(
        "--plots/--no-plots", help="Render plots (embedded in HTML).")] = True,
    overwrite: Annotated[bool, typer.Option(
        "--overwrite", help="Replace existing report files.")] = False,
    progress: Annotated[bool, typer.Option(
        "--progress/--no-progress", help="Stage messages on stderr.")] = True,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
) -> None:
    """Full report for one bag: inventory, rates, data quality, sensors, TF, optional sync."""
    from bagintel.reporting.report_output import FORMATS, write_report
    from bagintel.services.report import build_report

    def work():
        alias = {"md": "markdown", "htm": "html"}
        req = [alias.get(f.strip().lower(), f.strip().lower()) for f in formats.split(",")
               if f.strip()]
        fmts = FORMATS if "all" in req or not req else tuple(dict.fromkeys(req))
        bad = [f for f in fmts if f not in FORMATS]
        if bad:
            raise InvalidInputError(f"Unknown report format(s): {', '.join(bad)}.",
                                    hint="Use html, markdown, json or all.")
        targets = [t.strip() for t in (sync_topics or "").split(",") if t.strip()]
        if bool(sync_reference) != bool(targets):
            raise InvalidInputError("--sync-reference and --sync-topics go together.")
        if plots:
            require("matplotlib", "Plotting", "pass --no-plots")
        if "html" in fmts:
            require("jinja2", "The HTML report", "use --format markdown,json")
        stage = (lambda s: err.print(f"[{s}]", style="dim", highlight=False, markup=False)) \
            if progress else None
        rep = build_report(path, start_s=start, end_s=end, gap_ms=gap_ms,
                           sync_reference=sync_reference, sync_topics=targets,
                           sync_source=sync_source.value, sync_tolerance_ms=sync_tolerance_ms,
                           sync_allow_mixed=allow_mixed, ros_profile=ros_profile,
                           msg_defs=msg_defs, stage=stage)
        if stage:
            stage("write")
        return rep, write_report(rep, out_dir, formats=fmts, plots=plots, overwrite=overwrite)

    rep, written = _run("report", work)
    counts = {}
    for i in (*rep.analysis.issues, *rep.rates.issues, *(rep.sync.issues if rep.sync else ())):
        counts[i.severity.value] = counts.get(i.severity.value, 0) + 1
    out.print(f"{rep.summary.display_name}: report in {rep.elapsed_s:.1f}s "
              f"({', '.join(f'{v} {k}' for k, v in sorted(counts.items())) or 'no issues'})",
              highlight=False, markup=False)
    for p in written:
        if p.suffix != ".png":
            out.print(f"wrote {p}", highlight=False, markup=False)
    n_png = sum(1 for p in written if p.suffix == ".png")
    if n_png:
        out.print(f"wrote {n_png} plot(s) in {Path(out_dir) / 'plots'}", highlight=False,
                  markup=False)


class ExportFormat(StrEnum):
    csv = "csv"
    parquet = "parquet"


@app.command()
def export(
    path: BagPath,
    topic: Annotated[str | None, typer.Option(
        "--topic", help="Topic to export (or use --config).", show_default=False)] = None,
    fields: Annotated[str | None, typer.Option(
        "--fields", help="Comma-separated field paths, e.g. pose.pose.position.x,ranges[0]. "
        "Default: every field that fits the format.", show_default=False)] = None,
    fmt: Annotated[ExportFormat | None, typer.Option(
        "--format", help="csv or parquet (default: from the --out suffix, else parquet).",
        show_default=False)] = None,
    out_file: Annotated[Path | None, typer.Option(
        "--out", help="Output file for --topic.", show_default=False)] = None,
    config: Annotated[Path | None, typer.Option(
        "--config", help="YAML file with an 'exports:' list (several topics in one pass).",
        show_default=False)] = None,
    all_topics: Annotated[bool, typer.Option(
        "--all-topics", help="Export every topic, one file each, into --out-dir. Topics "
        "without messages or without a definition are listed and left out.")] = False,
    out_dir: Annotated[Path | None, typer.Option(
        "--out-dir", help="Output directory for --all-topics; base directory for relative "
        "'out' paths in --config.", show_default=False)] = None,
    include_binary: Annotated[bool, typer.Option(
        "--include-binary", help="Parquet only: include uint8[] payloads (images, clouds).",
    )] = False,
    skip_undecodable: Annotated[bool, typer.Option(
        "--skip-undecodable", help="Leave out messages that fail to decode (counted in the "
        "sidecar) instead of failing the export.")] = False,
    start: Annotated[str | None, typer.Option(
        "--start", help="Window start, seconds after the bag start (log time).",
        show_default=False)] = None,
    end: Annotated[str | None, typer.Option(
        "--end", help="Window end (exclusive), seconds after the bag start (log time).",
        show_default=False)] = None,
    overwrite: Annotated[bool, typer.Option(
        "--overwrite", help="Replace existing output files.")] = False,
    progress: Annotated[bool, typer.Option(
        "--progress/--no-progress", help="Progress bar on stderr (only on a terminal).",
    )] = True,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Export topic fields to CSV or Parquet, with a .meta.json sidecar per file."""
    from bagintel.services.export import (
        ExportSpec,
        all_topic_specs,
        export_topics,
        infer_format,
        load_export_config,
    )

    left_out: dict[str, str] = {}

    def work():
        modes = (topic is not None) + (config is not None) + all_topics
        if modes != 1:
            raise InvalidInputError("Give exactly one of --topic (with --out), --config or "
                                    "--all-topics (with --out-dir).")
        if all_topics:
            if fields or out_file:
                raise InvalidInputError("--fields and --out do not apply to --all-topics.",
                                        hint="Use --config to choose fields per topic.")
            if out_dir is None:
                raise InvalidInputError("--all-topics needs --out-dir DIR.")
            from bagintel.inventory.scanner import inspect_bag

            summary = inspect_bag(path, ros_profile=ros_profile, msg_defs=msg_defs)
            specs, skipped = all_topic_specs(summary, out_dir, fmt.value if fmt else "parquet",
                                             include_binary)
            left_out.update(skipped)
            if not specs:
                why = "; ".join(f"{t} ({r})" for t, r in skipped.items()) or "no topics"
                raise InvalidInputError(f"No topic can be exported: {why}.")
        elif config is not None:
            if fields or out_file or fmt:
                raise InvalidInputError("--fields, --format and --out apply to --topic; "
                                        "set them per entry in --config.")
            specs = load_export_config(config, out_dir)
        else:
            if out_file is None:
                raise InvalidInputError("--topic needs --out FILE.")
            f = infer_format(out_file, fmt.value if fmt else None)
            flist = tuple(x.strip() for x in fields.split(",") if x.strip()) if fields else None
            specs = [ExportSpec(topic, out_file, f, flist, include_binary)]
        if include_binary and config is not None:
            specs = [ExportSpec(s.topic, s.out, s.format, s.fields, True) for s in specs]
        if any(s.format == "parquet" for s in specs):
            require("pyarrow", "Parquet export", "use --format csv")

        def run(tick):
            return export_topics(path, specs, start_s=start, end_s=end, ros_profile=ros_profile,
                                 msg_defs=msg_defs, overwrite=overwrite,
                                 skip_undecodable=skip_undecodable, progress=tick,
                                 left_out=left_out if all_topics else None)

        return _with_progress(run, progress and not as_json)

    results = _run("export", work)
    if as_json:
        _print_json({"schema_version": JSON_SCHEMA_VERSION, "kind": "export",
                     "exports": to_jsonable(results), "left_out": left_out})
        return
    for r in results:
        out.print(f"{r.spec.topic} -> {r.spec.out} ({r.spec.format}): {r.rows:,} rows, "
                  f"{len(r.columns)} columns", highlight=False, markup=False)
        if r.skipped_fields:
            out.print(f"  skipped fields: {'; '.join(r.skipped_fields)}", style="yellow",
                      highlight=False, markup=False)
        if r.missing_values:
            out.print(f"  empty cells (index out of range): {r.missing_values}",
                      style="yellow", highlight=False, markup=False)
        if r.skipped_messages:
            out.print(f"  undecodable messages left out: {r.skipped_messages}", style="yellow",
                      highlight=False, markup=False)
        out.print(f"  sidecar {r.spec.sidecar}", style="dim", highlight=False, markup=False)
    for t, reason in left_out.items():
        out.print(f"left out {t}: {reason}", style="yellow", highlight=False, markup=False)


@app.command()
def sync(
    path: BagPath,
    reference: Annotated[str, typer.Option(
        "--reference", help="Reference topic, e.g. /odom.", show_default=False)],
    topics: Annotated[str, typer.Option(
        "--topics", help="Comma-separated target topics to compare with the reference.",
        show_default=False)],
    timestamp_source: Annotated[SyncSource, typer.Option(
        "--timestamp-source", help="header = header.stamp (default), log = recorder time, "
        "auto = header where available, else log (needs --allow-mixed if that mixes).",
    )] = SyncSource.header,
    tolerance_ms: Annotated[str, typer.Option(
        "--tolerance-ms", help="Match when |offset| <= this many ms.")] = "20",
    one_to_one: Annotated[bool, typer.Option(
        "--one-to-one", help="Use each target message at most once.")] = False,
    allow_mixed: Annotated[bool, typer.Option(
        "--allow-mixed", help="Allow comparing header time with log time when a topic has "
        "no usable header (reported as a fallback).")] = False,
    start: Annotated[str | None, typer.Option(
        "--start", help="Window start, seconds after the bag start (log time).",
        show_default=False)] = None,
    end: Annotated[str | None, typer.Option(
        "--end", help="Window end (exclusive), seconds after the bag start (log time).",
        show_default=False)] = None,
    out_dir: Annotated[Path | None, typer.Option(
        "--out", help="Directory for sync.json and plots/sync_*.png.", show_default=False)] = None,
    plots: Annotated[bool, typer.Option(
        "--plots/--no-plots", help="With --out, also render offset plots.")] = True,
    overwrite: Annotated[bool, typer.Option(
        "--overwrite", help="Replace existing output files.")] = False,
    progress: Annotated[bool, typer.Option(
        "--progress/--no-progress", help="Progress bar on stderr (only on a terminal).",
    )] = True,
    ros_profile: ProfileOpt = None,
    msg_defs: MsgDefsOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Timestamp alignment of target topics against a reference topic."""
    from bagintel.services.sync import analyze_sync

    targets = [t.strip() for t in topics.split(",") if t.strip()]

    def work():
        if out_dir is not None and plots:
            require("matplotlib", "Plotting", "pass --no-plots")

        def run(tick):
            report = analyze_sync(
                path, reference=reference, targets=targets,
                timestamp_source=timestamp_source.value, tolerance_ms=tolerance_ms,
                one_to_one=one_to_one, allow_mixed=allow_mixed, start_s=start, end_s=end,
                ros_profile=ros_profile, msg_defs=msg_defs, progress=tick)
            written = []
            if out_dir is not None:
                from bagintel.reporting.sync_output import write_sync

                written = write_sync(report, out_dir, overwrite=overwrite, plots=plots)
            return report, written

        return _with_progress(run, progress and not as_json)

    report, written = _run("sync", work)
    if as_json:
        from bagintel.reporting.sync_output import sync_to_json

        sys.stdout.write(json.dumps(sync_to_json(report), indent=2, allow_nan=False) + "\n")
    else:
        from bagintel.cli.render import render_sync

        render_sync(out, report)
    for p in written:
        err.print(f"wrote {p}", highlight=False)


@app.command()
def profiles(as_json: JsonOpt = False) -> None:
    """List the built-in ROS 2 type profiles usable with --ros-profile."""
    from bagintel.schemas.builtin_profiles import DEFAULT_PROFILE, available_profiles

    names = available_profiles()
    if as_json:
        _print_json({"profiles": list(names), "default": DEFAULT_PROFILE})
        return
    for n in names:
        out.print(f"{n}{'  (default)' if n == DEFAULT_PROFILE else ''}", highlight=False)


@app.command()
def gui(
    bag: Annotated[Path | None, typer.Argument(
        help="Bag to open (directory with metadata.yaml, or .mcap/.db3 file).")] = None,
) -> None:
    """Open the desktop GUI (needs the gui extra: pip install "bagintel\\[gui]")."""
    from bagintel.gui.app import check_gui_dependencies, run

    def work():
        check_gui_dependencies()
        return run(bag)

    code = _run("gui", work)
    raise typer.Exit(code or 0)


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":
    main()
