"""Write a ``FullReport`` as report.json / report.md / report.html plus plots/*.png."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bagintel.reporting.io import (
    atomic_write_text,
    check_output_dir,
    dumps_json,
    refuse_existing,
)

FORMATS = ("html", "markdown", "json")
FILE_NAMES = {"html": "report.html", "markdown": "report.md", "json": "report.json"}
_PLOT_SUFFIXES = ("_xy.png", "_velocity.png", "_imu.png", "_scans.png")


def plot_rates(rep: Any, out_dir: Path) -> Path | None:
    """Horizontal bars: median rate per topic from log time and header time."""
    from bagintel.reporting.plots import _plt

    rows = [(t.topic, t.log_time.median_rate_hz if t.log_time else None,
             t.header_time.median_rate_hz if t.header_time else None)
            for t in rep.rates.topics]
    rows = [r for r in rows if r[1] or r[2]]
    if not rows:
        return None
    plt = _plt()
    from matplotlib.ticker import FuncFormatter

    fig, ax = plt.subplots(figsize=(9, 0.3 * len(rows) + 1.2))
    y = range(len(rows))
    h = 0.4
    ax.barh([i - h / 2 for i in y], [r[1] or 0 for r in rows], h, label="log time",
            color="#1f6fb2")
    ax.barh([i + h / 2 for i in y], [r[2] or 0 for r in rows], h, label="header time",
            color="#e08a1e")
    ax.set_yticks(list(y), [r[0] for r in rows], fontsize=8)
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xlabel("median rate [Hz] (log scale)")
    plain = FuncFormatter(lambda v, _: f"{v:g}")
    ax.xaxis.set_major_formatter(plain)
    ax.xaxis.set_minor_formatter(FuncFormatter(
        lambda v, _: f"{v:g}" if str(f"{v:g}")[0] in "25" else ""))
    ax.grid(axis="x", alpha=0.3, which="both")
    ax.legend(loc="lower right", fontsize=8)
    fig.tight_layout()
    path = out_dir / "rates_overview.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


def write_report(rep: Any, out_dir: Path, *, formats: tuple[str, ...] = FORMATS,
                 plots: bool = True, overwrite: bool = False) -> list[Path]:
    """Write the selected formats (and plots, which HTML embeds and Markdown links)."""
    from bagintel.reporting.json_report import report_to_json
    from bagintel.reporting.report_models import build_view

    out = check_output_dir(out_dir, rep.summary.input_path)
    targets = [out / FILE_NAMES[f] for f in formats]
    plot_dir = out / "plots"
    refuse_existing([*targets, *(sorted(plot_dir.glob("*.png")) if plots else [])], overwrite)

    written: list[Path] = []
    plot_files: dict[str, list[str]] = {}
    if plots:
        from bagintel.reporting.plots import slug, write_plots
        from bagintel.reporting.sync_output import plot_sync

        plot_dir.mkdir(parents=True, exist_ok=True)
        rp = plot_rates(rep, plot_dir)
        if rp:
            written.append(rp)
            plot_files["rates"] = [f"plots/{rp.name}"]
        sensor_pngs = write_plots(rep.analysis, plot_dir)
        written += sensor_pngs
        for sensor in rep.analysis.sensors:
            names = [f"{slug(sensor.topic)}{suf}" for suf in _PLOT_SUFFIXES]
            got = [f"plots/{p.name}" for p in sensor_pngs if p.name in names]
            if got:
                plot_files[sensor.topic] = sorted(got, key=lambda n: names.index(n[6:]))
        if rep.sync:
            sp = plot_sync(rep.sync, plot_dir)
            written += sp
            plot_files["sync"] = [f"plots/{p.name}" for p in sp]

    view = build_view(rep, plot_files)
    for f in formats:
        target = out / FILE_NAMES[f]
        if f == "json":
            text = dumps_json(report_to_json(rep, plot_files))
        elif f == "markdown":
            from bagintel.reporting.markdown_report import render_markdown

            text = render_markdown(view)
        else:
            from bagintel.reporting.html_report import render_html

            text = render_html(view, out)
        atomic_write_text(target, text)
        written.insert(0, target)
    return written
