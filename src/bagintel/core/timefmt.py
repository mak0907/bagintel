"""Presentation helpers for integer-nanosecond timestamps.

Internally all times stay as ``int`` nanoseconds; these functions are for display only.
"""

from __future__ import annotations

from datetime import UTC, datetime

NS_PER_S = 1_000_000_000


def iso_utc(t_ns: int | None) -> str | None:
    """Format epoch nanoseconds as ISO-8601 UTC with full nanosecond precision."""
    if t_ns is None:
        return None
    sec, nsec = divmod(t_ns, NS_PER_S)
    base = datetime.fromtimestamp(sec, UTC).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{nsec:09d}Z"


def seconds(duration_ns: int | None) -> float | None:
    """Duration in seconds (float) for display. Safe: durations are small numbers."""
    return None if duration_ns is None else duration_ns / NS_PER_S


def human_duration(duration_ns: int | None) -> str:
    """Short human-readable duration such as ``7m 23.882s``."""
    if duration_ns is None:
        return "n/a"
    s = duration_ns / NS_PER_S
    if s < 60:
        return f"{s:.3f}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{int(m)}m {s:06.3f}s"
    h, m = divmod(m, 60)
    return f"{int(h)}h {int(m):02d}m {s:06.3f}s"


def human_bytes(n: int | None) -> str:
    """Bytes as a short string such as ``226.1 MB``."""
    if n is None:
        return "n/a"
    size = float(n)
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    raise AssertionError("unreachable")
