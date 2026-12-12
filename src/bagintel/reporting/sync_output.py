"""Write a ``SyncReport``: ``sync.json`` plus one offset plot per target."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from bagintel.core.models import to_jsonable
from bagintel.reporting.io import (
    atomic_write_text,
    check_output_dir,
    dumps_json,
    refuse_existing,
)
from bagintel.reporting.json_output import JSON_SCHEMA_VERSION


def sync_to_json(report: Any) -> dict:
    return {"schema_version": JSON_SCHEMA_VERSION, "kind": "sync", **to_jsonable(report)}


def plot_sync(report: Any, out_dir: Path) -> list[Path]:
    """Histogram of signed offsets and offset over time, one PNG per target topic."""
    from bagintel.reporting.plots import _plt, slug

    plt = _plt()
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    sources = {s.topic: s.source for s in report.sources}
    t0 = report.bag_start_ns or 0
    for p in report.plots:
        off_ms = p["offsets_ns"] / 1e6
        tol_ms = p["tolerance_ns"] / 1e6
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.5))
        ax1.hist(off_ms, bins=np.linspace(-tol_ms, tol_ms, 41), color="#1f6fb2")
        ax1.set_xlabel("offset target - reference [ms]")
        ax1.set_ylabel("matched pairs")
        ax1.set_title(f"{p['target']} vs {p['reference']}")
        ax1.grid(alpha=0.3)
        ax2.plot((p["ref_time_ns"] - t0) / 1e9, off_ms, ".", ms=2)
        ax2.axhline(0, color="k", lw=0.6)
        ax2.set_ylim(-tol_ms, tol_ms)
        ax2.set_xlabel(f"reference time since bag start [s] ({sources[p['reference']]})")
        ax2.set_ylabel("offset [ms]")
        ax2.set_title(f"{sources[p['target']]} vs {sources[p['reference']]}")
        ax2.grid(alpha=0.3)
        fig.tight_layout()
        path = out_dir / f"sync_{slug(p['reference'])}__{slug(p['target'])}.png"
        fig.savefig(path, dpi=110)
        plt.close(fig)
        written.append(path)
    return written


def write_sync(report: Any, out_dir: Path, *, overwrite: bool = False,
               plots: bool = True) -> list[Path]:
    out = check_output_dir(out_dir, report.input_path)
    target = out / "sync.json"
    from bagintel.reporting.plots import slug

    planned = [out / "plots" / f"sync_{slug(p['reference'])}__{slug(p['target'])}.png"
               for p in report.plots] if plots else []
    refuse_existing([target, *planned], overwrite)
    written = plot_sync(report, out / "plots") if plots else []
    atomic_write_text(target, dumps_json(sync_to_json(report)))
    return [target, *written]
