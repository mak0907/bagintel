"""Write an ``AnalysisReport``: ``analysis.json`` plus ``plots/*.png``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bagintel.core.models import to_jsonable
from bagintel.reporting.io import (
    atomic_write_text,
    check_output_dir,
    dumps_json,
    refuse_existing,
)
from bagintel.reporting.json_output import JSON_SCHEMA_VERSION


def analysis_to_json(report: Any) -> dict:
    return {"schema_version": JSON_SCHEMA_VERSION, "kind": "analysis", **to_jsonable(report)}


def write_analysis(report: Any, out_dir: Path, *, overwrite: bool = False,
                   plots: bool = True) -> list[Path]:
    """Write outputs; refuses to overwrite unless ``overwrite``. Returns written files."""
    out = check_output_dir(out_dir, report.input_path)
    target = out / "analysis.json"
    plot_dir = out / "plots"
    refuse_existing([target, *(sorted(plot_dir.glob("*.png")) if plots else [])], overwrite)
    written = []
    if plots:
        from bagintel.reporting.plots import write_plots

        written = write_plots(report, plot_dir)
    atomic_write_text(target, dumps_json(analysis_to_json(report)))
    return [target, *written]
