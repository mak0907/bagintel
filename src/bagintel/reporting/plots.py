"""Static PNG plots from ``AnalysisReport.plots`` (needs the ``report`` extra: matplotlib).

X axes use log time in seconds since the bag start. Units are the message's own (SI).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

from bagintel.core.errors import InvalidInputError

NS_PER_S = 1e9


def _plt() -> Any:
    try:
        import matplotlib
    except ImportError as exc:
        raise InvalidInputError(
            "Plotting needs matplotlib.",
            hint='Install the report extra: pip install "bagintel[report]" (or "bagintel[all]"), or pass --no-plots.',
        ) from exc
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def slug(topic: str) -> str:
    """File-name-safe version of a topic name."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", topic.strip("/")) or "root"


def _t(arrays: dict[str, np.ndarray], t0: int | None) -> np.ndarray:
    t = arrays["t_ns"]
    base = t0 if t0 is not None else (int(t[0]) if t.size else 0)
    return (t - base) / NS_PER_S


def _save(fig: Any, path: Path) -> Path:
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    return path


def plot_odometry(plt: Any, p: Any, out: Path, t0: int | None) -> list[Path]:
    a = p.arrays
    if not a["t_ns"].size:
        return []
    written = []
    fig, ax = plt.subplots(figsize=(6.5, 6))
    ax.plot(a["x"], a["y"], lw=1.2, color="#1f6fb2")
    ax.plot(a["x"][0], a["y"][0], "o", color="#2a9d3c", label="start")
    ax.plot(a["x"][-1], a["y"][-1], "s", color="#c0392b", label="end")
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xlabel(f"x [m] ({p.meta.get('frame_id') or 'frame?'})")
    ax.set_ylabel("y [m]")
    ax.set_title(f"{p.topic}: XY path")
    ax.grid(alpha=0.3)
    ax.legend()
    written.append(_save(fig, out / f"{slug(p.topic)}_xy.png"))
    plt.close(fig)

    t = _t(a, t0)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 5.5), sharex=True)
    ax1.plot(t, a["vx"], lw=0.8)
    ax1.set_ylabel("twist.linear.x [m/s]")
    ax1.grid(alpha=0.3)
    ax2.plot(t, a["wz"], lw=0.8, color="#d35400")
    ax2.set_ylabel("twist.angular.z [rad/s]")
    ax2.set_xlabel("log time since bag start [s]")
    ax2.grid(alpha=0.3)
    ax1.set_title(f"{p.topic}: velocity")
    written.append(_save(fig, out / f"{slug(p.topic)}_velocity.png"))
    plt.close(fig)
    return written


def plot_imu(plt: Any, p: Any, out: Path, t0: int | None) -> list[Path]:
    a = p.arrays
    if not a["t_ns"].size:
        return []
    t = _t(a, t0)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    for k, lbl in (("wx", "x"), ("wy", "y"), ("wz", "z")):
        ax1.plot(t, a[k], lw=0.6, label=lbl)
    ax1.set_ylabel("angular_velocity [rad/s]")
    ax1.legend(loc="upper right")
    ax1.grid(alpha=0.3)
    for k, lbl in (("ax", "x"), ("ay", "y"), ("az", "z")):
        ax2.plot(t, a[k], lw=0.6, label=lbl)
    ax2.set_ylabel("linear_acceleration [m/s²]")
    ax2.set_xlabel("log time since bag start [s]")
    ax2.legend(loc="upper right")
    ax2.grid(alpha=0.3)
    ax1.set_title(f"{p.topic}: IMU")
    path = _save(fig, out / f"{slug(p.topic)}_imu.png")
    plt.close(fig)
    return [path]


def plot_scans(plt: Any, p: Any, out: Path, t0: int | None) -> list[Path]:
    if not p.scans:
        return []
    fig, axes = plt.subplots(1, len(p.scans), figsize=(6 * len(p.scans), 6), squeeze=False)
    for ax, scan, name in zip(axes[0], p.scans, ("first scan", "last scan"), strict=False):
        r = scan["ranges"].astype(np.float64)
        ang = scan["angle_min"] + np.arange(r.size) * scan["angle_increment"]
        ok = np.isfinite(r) & (r >= scan["range_min"]) & (r <= scan["range_max"])
        ax.scatter(r[ok] * np.cos(ang[ok]), r[ok] * np.sin(ang[ok]), s=2)
        ax.plot(0, 0, "r^")
        ax.set_aspect("equal", adjustable="datalim")
        rel = "" if t0 is None else f" at {(scan['log_ns'] - t0) / NS_PER_S:.2f} s"
        ax.set_title(f"{p.topic}: {name}{rel} ({int(ok.sum())}/{r.size} valid)")
        ax.set_xlabel("x [m] (sensor frame)")
        ax.set_ylabel("y [m]")
        ax.grid(alpha=0.3)
    path = _save(fig, out / f"{slug(p.topic)}_scans.png")
    plt.close(fig)
    return [path]


_PLOTTERS = {"odometry": plot_odometry, "imu": plot_imu, "laser_scan": plot_scans}


def write_plots(report: Any, out_dir: Path) -> list[Path]:
    """Render every plottable series of ``report`` into ``out_dir``. Returns written files."""
    plt = _plt()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for p in report.plots:
        fn = _PLOTTERS.get(p.kind)
        if fn is not None:
            written.extend(fn(plt, p, out_dir, report.bag_start_ns))
    return written
